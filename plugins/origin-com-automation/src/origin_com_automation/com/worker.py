"""A serialized STA worker for all Origin COM calls."""

from __future__ import annotations

import queue
import threading
import traceback
from concurrent.futures import Future, wait
from dataclasses import dataclass
from typing import Any, Callable

from .errors import OriginAutomationError, OriginTimeoutError, WorkerNotRunningError


def _default_initialize() -> None:
    try:
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except ImportError:
        # Unit tests and non-Windows development can inject a fake initializer.
        return


def _default_finalize() -> None:
    try:
        import pythoncom

        pythoncom.CoUninitialize()
    except Exception:
        return


@dataclass
class _Job:
    fn: Callable[[], Any]
    future: Future


class SerialComWorker:
    """Run COM work in one dedicated, serialized apartment thread."""

    def __init__(
        self,
        *,
        initialize: Callable[[], None] = _default_initialize,
        finalize: Callable[[], None] = _default_finalize,
    ) -> None:
        self._initialize = initialize
        self._finalize = finalize
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._start_error: BaseException | None = None
        self._lifecycle = threading.Lock()
        self._stopping = False
        self._on_stop: Callable[[], None] | None = None

    @property
    def is_running(self) -> bool:
        return not self._stopping and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lifecycle:
            if self.is_running:
                return
            if self._thread and self._thread.is_alive():
                raise WorkerNotRunningError("COM worker is stopping")
            self._stopping = False
            self._jobs = queue.Queue()
            self._ready.clear()
            self._start_error = None
            self._thread = threading.Thread(target=self._run, name="origin-com-sta", daemon=True)
            self._thread.start()
            if not self._ready.wait(timeout=5):
                self._stopping = True
                self._jobs.put(None)
                raise OriginAutomationError("COM worker did not initialize within 5 seconds")
            if self._start_error is not None:
                error = self._start_error
                self._thread = None
                raise OriginAutomationError(f"COM worker initialization failed: {error}") from error

    def submit(self, fn: Callable[[], Any], *, timeout: float | None = None) -> Any:
        future: Future = Future()
        with self._lifecycle:
            if not self.is_running:
                raise WorkerNotRunningError("COM worker is not running")
            self._jobs.put(_Job(fn=fn, future=future))
        # An exception raised by fn (including TimeoutError) is not an STA timeout.
        done, _ = wait([future], timeout=timeout)
        if not done:
            future.cancel()  # Don't execute a queued mutation after its caller timed out.
            raise OriginTimeoutError("Origin COM operation exceeded its timeout")
        return future.result()

    def request_stop(self, on_stop: Callable[[], None] | None = None) -> None:
        """Drain the current call and release the STA, without waiting for blocked COM."""
        with self._lifecycle:
            if self.is_running:
                self._on_stop = on_stop
                self._stopping = True
                self._jobs.put(None)

    def stop(self, *, join_timeout: float = 5.0) -> None:
        thread = self._thread
        if thread is None:
            return
        self.request_stop()
        thread.join(timeout=join_timeout)
        if thread.is_alive():
            raise OriginAutomationError("COM worker did not stop before the shutdown timeout")

    def _run(self) -> None:
        try:
            self._initialize()
        except BaseException as exc:  # preserve the original startup failure for the caller
            self._start_error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            while True:
                job = self._jobs.get()
                if job is None:
                    return
                try:
                    if not job.future.set_running_or_notify_cancel():
                        continue
                    job.future.set_result(job.fn())
                except BaseException as exc:
                    # A traceback retains the failed adapter's locals (including
                    # COM proxies). Release them here before handing it to the caller.
                    current: BaseException | None = exc
                    seen = set()
                    while current is not None and id(current) not in seen:
                        seen.add(id(current))
                        if current.__traceback__:
                            traceback.clear_frames(current.__traceback__)
                        current = current.__cause__ or current.__context__
                    job.future.set_exception(exc)
                finally:
                    del job
        finally:
            try:
                if self._on_stop is not None:
                    self._on_stop()
            finally:
                self._on_stop = None
                self._finalize()
