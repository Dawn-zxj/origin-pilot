"""Session lifetime, serialization and COM error translation."""

from __future__ import annotations

import gc
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from functools import wraps
from pathlib import Path
from threading import RLock
from typing import Any

import psutil

from ..config import PluginConfig
from ..contracts import ResultEnvelope
from ..native.operations import (
    AnalysisOperationRegistry,
)
from .discovery import discover_registrations, executable_version
from .errors import (
    NoActiveSessionError,
    NoExistingOriginError,
    OriginAutomationError,
    OriginTimeoutError,
    OwnershipUnverifiedError,
    ProjectCloseUnconfirmedError,
)
from .project_support import (
    safe_attr as _safe_attr,
)
from .session import SessionManager
from .worker import SerialComWorker

logger = logging.getLogger(__name__)


SINGLE_INSTANCE_PROGIDS = {"Origin.ApplicationSI", "Origin.ApplicationCOMSI"}


OWNED_INSTANCE_PROGID = "Origin.Application"
ORIGIN_DISABLE_SAVE_PROMPT_SCRIPT = "doc -s;"
ORIGIN_DELAYED_EXIT_SCRIPT = "def timerproc { timer -k; exit; } timer 3;"


HRESULT_ERROR_CODES = {
    -2146959355: "CO_E_SERVER_EXEC_FAILURE",
    -2147418111: "RPC_CALL_REJECTED",
    -2147417848: "RPC_DISCONNECTED",
    -2147023174: "RPC_SERVER_UNAVAILABLE",
}
RETRYABLE_READ_ERRORS = {"RPC_CALL_REJECTED", "RPC_SERVER_UNAVAILABLE"}


def _default_dispatch(progid: str, attach: bool) -> Any:
    import win32com.client

    if attach:
        # SI/COMSI decide whether to reuse an existing instance. PID auditing
        # after activation determines whether that instance is plugin-owned.
        return win32com.client.Dispatch(progid)
    # Origin.Application is documented to always create a new instance.
    return win32com.client.DispatchEx(progid)


def is_origin_process_name(name: str) -> bool:
    return Path(name).stem.lower() == "origin64"


def _default_process_snapshot() -> set[int]:
    # psutil is a required dependency. A failed scan must not look like an empty desktop.
    return {
        proc.pid
        for proc in psutil.process_iter(["name"])
        if is_origin_process_name(str(proc.info["name"]))
    }


RECOVERY = {
    "recovery_tool": "origin_recover_session",
    "recovery_requires_same_server": True,
    "recovery_scope": "current_mcp_server_process",
}


def _serialized_operation(method: Callable[..., ResultEnvelope]) -> Callable[..., ResultEnvelope]:
    @wraps(method)
    def locked(self: "OriginRuntime", *args: Any, **kwargs: Any) -> ResultEnvelope:
        with self._operation_lock:
            self._current_stage = method.__name__
            started = time.perf_counter()
            result = method(self, *args, **kwargs)
            duration = int((time.perf_counter() - started) * 1000)
            logger.info("origin.%s %s %dms", method.__name__, result.error_code or "ok", duration)
            return replace(
                result,
                origin_version=result.origin_version or self._origin_version,
                duration_ms=duration if result.duration_ms is None else result.duration_ms,
            )

    return locked


def _owned_operation(method: Callable[..., ResultEnvelope]) -> Callable[..., ResultEnvelope]:
    """Check ownership under the same lock as the mutation."""

    @_serialized_operation
    @wraps(method)
    def run(self: "OriginRuntime", *args: Any, **kwargs: Any) -> ResultEnvelope:
        return self._guard_mutation() or method(self, *args, **kwargs)

    return run


def _exception_error_code(exc: Exception) -> str:
    hresult = getattr(exc, "hresult", None)
    if hresult is None and exc.args and isinstance(exc.args[0], int):
        hresult = exc.args[0]
    if isinstance(hresult, int):
        if hresult > 0x7FFFFFFF:
            hresult -= 0x100000000
        if hresult in HRESULT_ERROR_CODES:
            return HRESULT_ERROR_CODES[hresult]
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) in {32, 33}:
        return "FILE_LOCKED"
    if isinstance(exc, FileNotFoundError):
        return "PATH_NOT_FOUND"
    if isinstance(exc, PermissionError):
        return "PERMISSION_DENIED"
    return "COM_ERROR"


class OriginRuntime:
    """Own the COM proxy only inside a serialized worker thread."""

    def __init__(
        self,
        *,
        worker: Any | None = None,
        dispatch_factory: Callable[[str, bool], Any] | None = None,
        process_snapshot: Callable[[], set[int]] | None = None,
        process_terminator: Callable[[int], None] | None = None,
        config: PluginConfig | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.worker = worker or SerialComWorker()
        self.dispatch_factory = dispatch_factory or _default_dispatch
        self.process_snapshot = process_snapshot or _default_process_snapshot
        # Kept as an injection point for compatibility with earlier callers.
        # PID-only termination is intentionally never used because it cannot
        # prove that a process belongs to this COM activation.
        self.process_terminator = process_terminator
        self.sleep_fn = sleep_fn or time.sleep
        self.config = config or PluginConfig.from_environment(Path(__file__).resolve().parents[3])
        self._operation_lock = RLock()
        self.sessions = SessionManager()
        self._app: Any | None = None
        self._session_id: str | None = None
        self._project_path: Path | None = None
        self._source_path: Path | None = None
        self._protected_source_paths: set[Path] = set()
        self._protected_source_identities: set[tuple[int, int]] = set()
        self._origin_version: str | None = None
        self._exclusive = False
        self._poisoned = False
        self._retired = False
        self._current_stage: str | None = None
        self._analysis_operations = AnalysisOperationRegistry()

    @property
    def origin_version(self) -> str | None:
        return self._origin_version

    @property
    def operation_lock(self) -> RLock:
        """Hold across a multi-step workflow to prevent interleaved session changes."""
        return self._operation_lock

    @property
    def session_id(self) -> str | None:
        return self._session_id

    def _ensure_worker(self) -> None:
        start = getattr(self.worker, "start", None)
        if callable(start) and not getattr(self.worker, "is_running", False):
            start()

    def _submit(
        self,
        fn: Callable[[], Any],
        *,
        timeout: float | None = None,
        retryable: bool = False,
        stage: str | None = None,
    ) -> ResultEnvelope:
        started = time.perf_counter()
        if stage is not None:
            self._current_stage = stage

        def context_data(data: Any = None) -> Any:
            context: dict[str, Any] = {"stage": self._current_stage}
            if self._session_id:
                context["session_id"] = self._session_id
                try:
                    record = self.sessions.get(self._session_id)
                    context.update(
                        {
                            "owned": record.owned,
                            "owned_pid": record.pid if record.owned else None,
                        }
                    )
                except OriginAutomationError:
                    pass
            if isinstance(data, dict):
                return {**context, **data}
            return data if data is not None else context

        failure = self._session_failure()
        if failure:
            return failure
        warnings: list[str] = []
        for attempt in range(2):
            try:
                self._ensure_worker()
                data = self.worker.submit(
                    fn,
                    timeout=self.config.operation_timeout_s if timeout is None else timeout,
                )
                duration_ms = int((time.perf_counter() - started) * 1000)
                if isinstance(data, ResultEnvelope):
                    return replace(
                        data,
                        data=context_data(data.data),
                        warnings=[*warnings, *data.warnings],
                        duration_ms=data.duration_ms
                        if data.duration_ms is not None
                        else duration_ms,
                    )
                return ResultEnvelope.ok(
                    context_data(data), warnings=warnings, duration_ms=duration_ms
                )
            except OriginTimeoutError as exc:
                self._poisoned = True
                return ResultEnvelope.fail(
                    exc.code,
                    exc.message,
                    data=context_data(RECOVERY),
                    warnings=warnings,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            except OriginAutomationError as exc:
                return ResultEnvelope.fail(
                    exc.code,
                    exc.message,
                    data=context_data(),
                    warnings=warnings,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception as exc:
                error_code = _exception_error_code(exc)
                if error_code in {
                    "RPC_DISCONNECTED",
                    "RPC_SERVER_UNAVAILABLE",
                    "CO_E_SERVER_EXEC_FAILURE",
                }:
                    termination_warning = self._owned_process_termination_warning()
                    if termination_warning:
                        warnings.append(termination_warning)
                        error_code = "ORIGIN_PROCESS_TERMINATED"
                        self._poisoned = True
                    elif error_code == "RPC_DISCONNECTED":
                        self._poisoned = True
                if retryable and attempt == 0 and error_code in RETRYABLE_READ_ERRORS:
                    warnings.append(f"Retried once after {error_code}")
                    self.sleep_fn(0.25)
                    continue
                return ResultEnvelope.fail(
                    error_code,
                    str(exc),
                    data=context_data(),
                    warnings=warnings,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
        raise AssertionError("unreachable")

    def _session_failure(self) -> ResultEnvelope | None:
        if self._retired:
            return ResultEnvelope.fail(
                "CONTROLLER_RETIRED", "This controller was replaced after a COM failure"
            )
        if self._poisoned:
            return ResultEnvelope.fail(
                "SESSION_POISONED",
                "Recover the session in the same MCP server process",
                data=dict(RECOVERY),
                duration_ms=0,
            )
        return None

    def _guard_mutation(self) -> ResultEnvelope | None:
        failure = self._session_failure()
        if failure:
            return failure
        if not self._session_id:
            return ResultEnvelope.fail(
                "NO_ACTIVE_SESSION",
                "Start an owned Origin session before issuing a mutating operation",
            )
        record = self.sessions.get(self._session_id)
        if not record.owned:
            return ResultEnvelope.fail(
                "ATTACHED_SESSION_PROTECTED",
                "Mutating Origin operations are disabled for an attached user-owned session",
            )
        return None

    def _require_app(self) -> Any:
        if self._app is None or not self._session_id:
            raise NoActiveSessionError("Start or attach to an Origin session first")
        return self._app

    def _clear_session_state(self) -> None:
        self._app = None
        self._session_id = None
        self._project_path = None
        self._source_path = None
        self._protected_source_paths.clear()
        self._protected_source_identities.clear()
        self._exclusive = False
        self._poisoned = False
        self._analysis_operations = AnalysisOperationRegistry()

    def _owned_process_termination_warning(self) -> str | None:
        if not self._session_id:
            return None
        try:
            record = self.sessions.get(self._session_id)
            current_pids = set(self.process_snapshot())
        except Exception:
            return None
        if not record.owned or record.pid is None or record.pid in current_pids:
            return None
        try:
            from ..tools.health import find_origin_scheduled_tasks

            tasks = find_origin_scheduled_tasks()
        except Exception:
            tasks = []
        task_note = f" Candidate cleanup tasks: {', '.join(tasks)}." if tasks else ""
        return f"Plugin-owned Origin PID {record.pid} disappeared during the COM call.{task_note}"

    def _wait_for_pid_exit(
        self,
        pid: int,
        *,
        attempts: int = 100,
        interval_s: float = 0.2,
    ) -> tuple[bool, set[int] | None]:
        last_snapshot: set[int] | None = None
        for attempt in range(attempts):
            try:
                last_snapshot = set(self.process_snapshot())
            except Exception:
                return False, last_snapshot
            if pid not in last_snapshot:
                return True, last_snapshot
            if attempt + 1 < attempts:
                self.sleep_fn(interval_s)
        return False, last_snapshot

    @_serialized_operation
    def start(
        self,
        *,
        progid: str | None = None,
        visible: bool | None = None,
        attach: bool | None = None,
        exclusive: bool = False,
    ) -> ResultEnvelope:
        failure = self._session_failure()
        if failure:
            return failure
        if self._session_id and self._app is not None:
            record = self.sessions.get(self._session_id)
            requested_attach = self.config.attach if attach is None else attach
            requested_visible = self.config.visible if visible is None else visible
            conflicts = []
            if progid is not None and progid != record.progid:
                conflicts.append("progid")
            if bool(requested_attach) == record.owned:
                conflicts.append("attach")
            if bool(requested_visible) != record.visible:
                conflicts.append("visible")
            if bool(exclusive) != self._exclusive:
                conflicts.append("exclusive")
            if conflicts:
                return ResultEnvelope.fail(
                    "SESSION_ALREADY_ACTIVE_CONFLICT",
                    f"An Origin session is already active with conflicting options: {', '.join(conflicts)}",
                )
            return ResultEnvelope.ok(
                {
                    "session_id": self._session_id,
                    "already_active": True,
                    "progid": record.progid,
                    "pid": record.pid,
                    "owned": record.owned,
                    "visible": record.visible,
                    "exclusive_requested": exclusive,
                    "exclusive": self._exclusive,
                    "exclusive_mode": "si_session_lock" if self._exclusive else None,
                    "process_isolated": record.owned and record.pid is not None,
                }
            )
        visible = self.config.visible if visible is None else visible
        attach = self.config.attach if attach is None else attach
        progid = (
            progid
            or self.config.origin_progid
            or ("Origin.ApplicationSI" if attach else OWNED_INSTANCE_PROGID)
        )
        if exclusive and not attach:
            return ResultEnvelope.fail(
                "EXCLUSIVE_REQUIRES_ATTACH",
                "exclusive=true is only supported for an explicitly attached read-only SI/COMSI session",
                data={"exclusive_requested": True, "attach_requested": False, "progid": progid},
            )
        if attach and progid not in SINGLE_INSTANCE_PROGIDS:
            return ResultEnvelope.fail(
                "ATTACH_UNSUPPORTED",
                "attach=true requires Origin.ApplicationSI or Origin.ApplicationCOMSI",
                data={"attach_requested": True, "progid": progid},
            )
        if not attach and progid != OWNED_INSTANCE_PROGID:
            return ResultEnvelope.fail(
                "OWNED_PROGID_UNSUPPORTED",
                "Owned sessions require Origin.Application with DispatchEx fresh-instance activation",
                data={"attach_requested": False, "progid": progid},
            )
        registrations = discover_registrations()
        selected_registration = next(
            (item for item in registrations if item.progid == progid and item.available),
            None,
        )
        version_hint = (
            executable_version(selected_registration.server_path) if selected_registration else None
        )

        def activate() -> dict[str, Any]:
            before = set(self.process_snapshot())
            if attach and not before:
                raise NoExistingOriginError(
                    "attach=true requires an already running Origin instance"
                )
            try:
                app = self.dispatch_factory(progid, attach)
            except Exception as activation_error:
                warnings: list[str] = []
                try:
                    after_failure = set(self.process_snapshot())
                except Exception as snapshot_error:
                    after_failure = None
                    warnings.append(
                        f"Could not audit Origin PIDs after failed COM activation: {snapshot_error}"
                    )
                new_after_failure = after_failure - before if after_failure is not None else set()
                if new_after_failure:
                    warnings.append(
                        "New Origin PIDs appeared during failed activation and were not terminated "
                        "because COM returned no proxy and PID ownership is unproven"
                    )
                return ResultEnvelope.fail(
                    _exception_error_code(activation_error),
                    str(activation_error),
                    data={
                        "progid": progid,
                        "attach_requested": attach,
                        "pids_before": sorted(before),
                        "pids_after": (
                            sorted(after_failure) if after_failure is not None else None
                        ),
                        "new_pids": sorted(new_after_failure),
                        "activation_cleanup_attempted": False,
                        "activation_cleanup_confirmed": False,
                        "pids_after_cleanup": (
                            sorted(after_failure) if after_failure is not None else None
                        ),
                        "pid_binding_confirmed": False,
                    },
                    warnings=warnings,
                    origin_version=version_hint,
                )
            after = set(self.process_snapshot())
            new_pids = after - before
            # An SI attach can also create a new instance. Wait briefly so a
            # delayed process is classified correctly before granting rights.
            attempts = 49 if not attach else 9
            for _ in range(attempts):
                if new_pids:
                    break
                self.sleep_fn(0.1)
                try:
                    after = set(self.process_snapshot())
                except (StopIteration, RuntimeError):
                    break
                new_pids = after - before
            if attach and new_pids:
                raise OwnershipUnverifiedError(
                    "An Origin PID appeared during attach; refusing to claim or close the ambiguous proxy"
                )
            if len(new_pids) > 1:
                raise OwnershipUnverifiedError(
                    "COM activation created multiple Origin processes; ownership is ambiguous"
                )
            owned = not attach
            if owned and not new_pids:
                raise OwnershipUnverifiedError(
                    "DispatchEx returned a fresh Origin proxy but exactly one new audit PID was not observed"
                )
            if owned:
                try:
                    app.Visible = 1 if visible else 0
                except Exception:
                    pass
            version = _safe_attr(app, "Version") or _safe_attr(app, "VersionS") or version_hint
            if exclusive:
                begin_session = getattr(app, "BeginSession", None)
                if not callable(begin_session):
                    raise OwnershipUnverifiedError(f"{progid} does not expose BeginSession")
                if begin_session() in (False, 0):
                    raise OwnershipUnverifiedError(
                        "Origin rejected the exclusive BeginSession lock"
                    )
            self._origin_version = str(version) if version else None
            self._exclusive = exclusive
            self._app = app
            self._protected_source_paths.clear()
            self._protected_source_identities.clear()
            pid = (
                next(iter(new_pids))
                if owned
                else (next(iter(before)) if len(before) == 1 else None)
            )
            record = self.sessions.register(
                progid=progid,
                pid=pid,
                owned=owned,
                visible=visible,
            )
            self._session_id = record.session_id
            return {
                "session_id": record.session_id,
                "progid": progid,
                "pid": pid,
                "owned": owned,
                "visible": visible,
                "attach_requested": attach,
                "exclusive_requested": exclusive,
                "exclusive": self._exclusive,
                "exclusive_mode": "si_session_lock" if self._exclusive else None,
                "process_isolated": owned and pid is not None,
                "activation_mode": (
                    "dispatch_ex_fresh_instance" if owned else "si_read_only_attach"
                ),
                "ownership_basis": (
                    "Origin.Application DispatchEx fresh-instance contract"
                    if owned
                    else "Explicit SI/COMSI attachment"
                ),
                "pids_before": sorted(before),
                "pids_after": sorted(after),
                "new_pids": sorted(new_pids),
                "observed_new_pid": next(iter(new_pids)) if len(new_pids) == 1 else None,
                "pid_binding_confirmed": False,
            }

        activated = self._submit(activate, stage="activate")
        if (
            not activated.success
            and not self._poisoned
            and isinstance(self.worker, SerialComWorker)
        ):
            self.worker.stop()
        return activated

    @_serialized_operation
    def abandon_poisoned_session(self) -> ResultEnvelope:
        """Quarantine a timed-out worker without calling into its blocked STA thread."""

        if self._retired or not self._poisoned:
            return ResultEnvelope.fail(
                "RECOVERY_NOT_REQUIRED",
                "The active controller is not poisoned by a COM timeout",
            )
        session_id = self._session_id
        record = self.sessions.get(session_id) if session_id else None
        try:
            current_pids = set(self.process_snapshot())
        except Exception:
            current_pids = None
        owned_pid = record.pid if record and record.owned else None
        process_still_running = (
            owned_pid in current_pids
            if owned_pid is not None and current_pids is not None
            else None
        )
        if record is not None:
            record.active = False

        # A late reply must not leave the last proxy reference on an MCP thread.
        self._retired = True
        if isinstance(self.worker, SerialComWorker) and self.worker.is_running:
            self.worker.request_stop(self._clear_session_state)
        else:
            self._clear_session_state()
        return ResultEnvelope.ok(
            {
                "recovered": True,
                "previous_session_id": session_id,
                "owned": bool(record and record.owned),
                "owned_pid": owned_pid,
                "worker_abandoned": True,
                "process_still_running": process_still_running,
                "process_cleanup_attempted": False,
                "process_cleanup_confirmed": process_still_running is False,
                "cleanup_policy": "no_pid_termination_without_confirmed_proxy_binding",
                "stage": "controller_replaced",
            },
            warnings=(
                [
                    f"Owned Origin PID {owned_pid} is still present; it was not terminated "
                    "because proxy-to-PID binding is not independently confirmed"
                ]
                if process_still_running
                else []
            ),
        )

    @_owned_operation
    def close_project(self, *, discard_changes: bool = False) -> ResultEnvelope:
        def close() -> dict[str, Any]:
            app = self._require_app()
            if bool(_safe_attr(app, "IsModified", False)) and not discard_changes:
                raise OriginAutomationError(
                    "Project has unsaved changes; pass discard_changes=true to close it"
                )
            created = app.NewProject()
            if created not in (True, 1):
                raise ProjectCloseUnconfirmedError(
                    "Origin did not confirm that a new project replaced the active project"
                )
            self._project_path = None
            self._source_path = None
            self._analysis_operations = AnalysisOperationRegistry()
            return {"closed": True, "discarded_changes": discard_changes}

        return self._submit(close)

    @_serialized_operation
    def shutdown(self) -> ResultEnvelope:
        session_id = self._session_id
        if not session_id:
            return self._session_failure() or ResultEnvelope.ok(
                {"shutdown": False, "reason": "no_active_session"}
            )
        record = self.sessions.get(session_id)

        if self._poisoned:
            try:
                current_pids = set(self.process_snapshot())
            except Exception:
                current_pids = None
            process_still_running = (
                record.pid in current_pids
                if record.pid is not None and current_pids is not None
                else None
            )
            return ResultEnvelope.fail(
                "SESSION_POISONED",
                "Normal shutdown was skipped because the COM worker is blocked; use origin_recover_session",
                data={
                    "shutdown": False,
                    "session_id": session_id,
                    "owned": record.owned,
                    "owned_pid": record.pid,
                    "process_still_running": process_still_running,
                    **RECOVERY,
                    "stage": "poisoned_fast_fail",
                },
                duration_ms=0,
            )

        try:
            pids_before = set(self.process_snapshot())
        except Exception:
            pids_before = None

        def release() -> dict[str, Any]:
            app = self._require_app()
            try:
                if not record.owned:
                    if self._exclusive:
                        app.EndSession()
                    return {"shutdown": False, "detached": True, "owned": False}
                if app.Execute(ORIGIN_DISABLE_SAVE_PROMPT_SCRIPT) in (False, 0):
                    raise OriginAutomationError("Origin rejected save-prompt suppression")
                if app.NewProject() not in (True, 1):
                    raise OriginAutomationError("Origin could not release the owned project")
                # Flush cyclic pywin32 wrappers while their COM server is still alive.
                gc.collect()
                if app.Execute(ORIGIN_DELAYED_EXIT_SCRIPT) in (False, 0):
                    raise OriginAutomationError("Origin rejected delayed exit scheduling")
                return {
                    "shutdown": True,
                    "owned": True,
                    "pid": record.pid,
                    "shutdown_method": "labtalk_delayed_exit",
                }
            finally:
                self._clear_session_state()
                del app

        result = self._submit(release, stage="shutdown")
        if self._poisoned:
            return result
        self.sessions.detach(session_id)
        if record.owned and result.success and record.pid is not None:
            exited, pids_after = self._wait_for_pid_exit(record.pid)
            shutdown_data = {
                **(result.data or {}),
                "pids_before": sorted(pids_before) if pids_before is not None else None,
                "pids_after": sorted(pids_after) if pids_after is not None else None,
                "exit_confirmed": exited,
            }
            if not exited:
                result = ResultEnvelope.fail(
                    "SHUTDOWN_UNCONFIRMED",
                    f"Origin Exit returned but owned PID {record.pid} is still present or could not be checked",
                    data=shutdown_data,
                    duration_ms=result.duration_ms,
                )
            else:
                result = ResultEnvelope.ok(
                    shutdown_data,
                    warnings=result.warnings,
                    duration_ms=result.duration_ms,
                )
        stop = getattr(self.worker, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception as exc:
                if result.success:
                    return ResultEnvelope.fail("WORKER_STOP_FAILED", str(exc))
        return result
