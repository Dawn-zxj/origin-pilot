"""Open, save, replace and inventory projects."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..contracts import Artifact, ResultEnvelope
from ..native.operations import AnalysisOperationRegistry
from ..services.projects import (
    SourceOverwriteError,
    copy_project,
    project_signature,
    validate_project_artifact,
)
from .errors import (
    ProjectCloseUnconfirmedError,
    ProjectSaveUnconfirmedError,
)
from .graph_data import _describe_data_plot, _origin_text, _worksheet_column_catalog
from .project_support import (
    collection_items as _collection_items,
    file_identity as _file_identity,
    required_attr as _required_attr,
    required_collection_items as _required_collection_items,
    safe_attr as _safe_attr,
    safe_call as _safe_call,
    same_file_path as _same_file_path,
)
from .runtime import (
    OriginRuntime,
    _exception_error_code,
    _owned_operation,
    _serialized_operation,
)


def _project_structure_fingerprint(app: Any) -> dict[str, list[dict[str, Any]]]:
    fingerprint: dict[str, list[dict[str, Any]]] = {}
    worksheet_catalog = _worksheet_column_catalog(app)
    for collection_name in ("WorksheetPages", "GraphPages", "MatrixPages"):
        pages: list[dict[str, Any]] = []
        for page in _required_collection_items(_required_attr(app, collection_name)):
            page_name = str(_required_attr(page, "Name", ""))
            page_layers: list[dict[str, Any]] = []
            for layer_position, raw_layer in enumerate(
                _required_collection_items(_required_attr(page, "Layers"))
            ):
                layer_name = str(_required_attr(raw_layer, "Name", ""))
                layer = raw_layer
                try:
                    if collection_name == "GraphPages":
                        layer = (
                            app.FindGraphLayer(f"[{page_name}]{layer_position + 1}") or raw_layer
                        )
                    elif collection_name == "WorksheetPages" and layer_name:
                        layer = app.FindWorksheet(f"[{page_name}]{layer_name}") or raw_layer
                    elif collection_name == "MatrixPages" and layer_name:
                        layer = app.FindMatrixSheet(f"[{page_name}]{layer_name}") or raw_layer
                except Exception:
                    layer = raw_layer
                layer_fingerprint: dict[str, Any] = {
                    "name": layer_name,
                    "long_name": str(_required_attr(layer, "LongName", "")),
                    "index": _required_attr(layer, "Index"),
                }
                if collection_name == "WorksheetPages":
                    columns = _required_attr(layer, "Columns") or _required_attr(
                        layer,
                        "DataObjectBases",
                    )
                    layer_fingerprint.update(
                        {
                            "rows": _required_attr(layer, "Rows"),
                            "cols": _required_attr(layer, "Cols"),
                            "columns": [
                                {
                                    "index": _required_attr(column, "Index", position),
                                    "name": str(_required_attr(column, "Name", "")),
                                    "long_name": str(_required_attr(column, "LongName", "")),
                                    "units": str(_required_attr(column, "Units", "")),
                                    "comments": str(_required_attr(column, "Comments", "")),
                                    "plot_designation": _required_attr(
                                        column,
                                        "PlotDesignation",
                                    ),
                                    "dataset_name": _origin_text(
                                        _safe_call(column, "GetDatasetName")
                                    ),
                                    "range": _origin_text(_required_attr(column, "Range")),
                                }
                                for position, column in enumerate(
                                    _required_collection_items(columns)
                                )
                            ],
                        }
                    )
                elif collection_name == "GraphPages":
                    plots = _required_collection_items(_required_attr(layer, "DataPlots"))
                    plot_fingerprints: list[dict[str, Any]] = []
                    for plot_position, plot in enumerate(plots, start=1):
                        base = {
                            "name": str(_required_attr(plot, "Name", "")),
                            "type": str(_required_attr(plot, "TypeName", "")),
                            "range": str(_required_attr(plot, "Range", "")),
                        }
                        described = _describe_data_plot(
                            app,
                            layer,
                            plot,
                            base,
                            graph_name=page_name,
                            layer_position=layer_position + 1,
                            plot_index=plot_position,
                            catalog=worksheet_catalog,
                        )
                        plot_fingerprints.append(
                            {
                                key: described.get(key)
                                for key in (
                                    "plot_index",
                                    "dataset_name",
                                    "source_workbook",
                                    "source_worksheet",
                                    "x_column",
                                    "x_long_name",
                                    "x_dataset_name",
                                    "x_range",
                                    "y_column",
                                    "y_long_name",
                                    "y_dataset_name",
                                    "y_range",
                                    "label_column",
                                    "label_long_name",
                                    "label_dataset_name",
                                    "label_range",
                                    "range",
                                )
                            }
                        )
                    layer_fingerprint["data_plots"] = plot_fingerprints
                else:
                    layer_fingerprint.update(
                        {
                            "rows": _required_attr(layer, "Rows"),
                            "cols": _required_attr(layer, "Cols"),
                        }
                    )
                page_layers.append(layer_fingerprint)
            pages.append(
                {
                    "name": page_name,
                    "long_name": str(_required_attr(page, "LongName", "")),
                    "layers": page_layers,
                }
            )
        fingerprint[collection_name] = sorted(
            pages,
            key=lambda item: (item["name"].casefold(), item["long_name"].casefold()),
        )
    return fingerprint


def _project_file_metadata(path: Path) -> dict[str, Any]:
    signature = project_signature(path)
    if signature is None:
        raise FileNotFoundError(f"Origin project does not exist: {path}")
    size_bytes, mtime_ns, digest = signature
    identity = _file_identity(path)
    return {
        "path": str(path),
        "size_bytes": size_bytes,
        "mtime_ns": mtime_ns,
        "sha256": digest,
        "file_identity": list(identity) if identity is not None else None,
    }


class ProjectOperations(OriginRuntime):
    @_owned_operation
    def open_project(
        self,
        *,
        source_path: str,
        working_copy_path: str | None = None,
    ) -> ResultEnvelope:
        source = Path(source_path).expanduser().resolve()
        if working_copy_path is None:
            working = source.with_name(
                f"{source.stem}.codex-working-{uuid4().hex[:8]}{source.suffix}"
            )
        else:
            working = Path(working_copy_path).expanduser().resolve()
        try:
            self._current_stage = "copy"
            copied = copy_project(source, working)
        except (OSError, ValueError) as exc:
            return ResultEnvelope.fail("PROJECT_COPY_FAILED", str(exc))
        # A COM Load can partially switch projects before raising. Protect the
        # original as soon as the working copy exists, for the whole session.
        self._protected_source_paths.add(source)
        source_identity = _file_identity(source)
        if source_identity is not None:
            self._protected_source_identities.add(source_identity)

        def load() -> dict[str, Any]:
            app = self._require_app()
            # Load can switch the active project before reporting an error.
            # Until it succeeds, no prior source remains authorized for replacement.
            self._project_path = None
            self._source_path = None
            self._analysis_operations = AnalysisOperationRegistry()
            self._current_stage = "load"
            loaded = app.Load(str(copied), False)
            if loaded is False:
                raise OSError(f"Origin rejected project load: {copied}")
            self._current_stage = "activate"
            self._project_path = copied
            self._source_path = source
            self._current_stage = "validate"
            return {
                "source_path": str(source),
                "working_copy_path": str(copied),
                "completed_stages": ["copy", "load", "activate", "validate"],
                "working_copy_exists": copied.is_file(),
            }

        result = self._submit(load, stage="load")
        if result.success:
            result = ResultEnvelope.ok(
                result.data,
                warnings=["Source project was copied before COM opened it"],
                artifacts=[Artifact(str(copied), "origin_project")],
                duration_ms=result.duration_ms,
            )
        return result

    @_owned_operation
    def save_project_copy(self, *, target_path: str, overwrite: bool = False) -> ResultEnvelope:
        target = Path(target_path).expanduser().resolve()
        target_identity = _file_identity(target)
        if any(_same_file_path(target, source) for source in self._protected_source_paths) or (
            target_identity is not None and target_identity in self._protected_source_identities
        ):
            return ResultEnvelope.fail(
                "SOURCE_OVERWRITE_BLOCKED",
                "Save target resolves to the original source project",
            )
        if self._project_path and target == self._project_path:
            return ResultEnvelope.fail(
                "SOURCE_OVERWRITE_BLOCKED", "Save target must differ from the working project"
            )
        if target.exists() and not overwrite:
            return ResultEnvelope.fail(
                "OUTPUT_EXISTS", f"Refusing to overwrite existing output: {target}"
            )
        before_signature = project_signature(target)

        def save() -> dict[str, Any]:
            app = self._require_app()
            target.parent.mkdir(parents=True, exist_ok=True)
            run = getattr(app, "Run", None)
            if callable(run) and run() is False:
                raise OSError("Origin did not finish pending recalculation before save")
            saved = app.Save(str(target))
            if saved not in (True, 1):
                raise ProjectSaveUnconfirmedError(
                    f"Origin did not explicitly confirm the project save: {target}"
                )
            if not validate_project_artifact(target):
                raise ProjectSaveUnconfirmedError(
                    f"Origin did not create a plausibly sized project file: {target}"
                )
            after_signature = project_signature(target)
            if before_signature is not None and after_signature == before_signature:
                raise ProjectSaveUnconfirmedError(
                    f"Origin reported success but the existing project file did not change: {target}"
                )
            modified = _safe_attr(app, "IsModified")
            if modified is True:
                raise ProjectSaveUnconfirmedError(
                    "Origin still reports unsaved project changes after Save"
                )
            self._project_path = target
            return {
                "path": str(target),
                "size_bytes": target.stat().st_size,
                "modified": modified,
                "project_name": str(_safe_attr(app, "Name", "")),
            }

        result = self._submit(save)
        if result.success:
            result = ResultEnvelope.ok(
                result.data,
                artifacts=[Artifact(str(target), "origin_project")],
                duration_ms=result.duration_ms,
            )
        return result

    @_owned_operation
    def save_and_replace_source(
        self,
        *,
        source_path: str,
        overwrite: bool = False,
        allow_source_overwrite: bool = False,
        expected_source_sha256: str,
        keep_backup: bool = True,
    ) -> ResultEnvelope:
        if not overwrite or not allow_source_overwrite:
            return ResultEnvelope.fail(
                "SOURCE_REPLACE_CONFIRMATION_REQUIRED",
                "Source replacement requires overwrite=true and allow_source_overwrite=true",
            )
        expected_digest = str(expected_source_sha256).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
            return ResultEnvelope.fail(
                "INVALID_SOURCE_SHA256",
                "expected_source_sha256 must be a 64-character SHA-256 digest",
            )
        if self._source_path is None:
            return ResultEnvelope.fail(
                "NO_PROTECTED_SOURCE",
                "No source project is associated with the active working-copy session",
            )
        requested_source = Path(source_path).expanduser().resolve()
        source = self._source_path.resolve()
        if not _same_file_path(requested_source, source):
            return ResultEnvelope.fail(
                "SOURCE_PATH_MISMATCH",
                "source_path must identify the current working copy's protected source",
            )
        if source.suffix.lower() != ".opju":
            return ResultEnvelope.fail(
                "UNSUPPORTED_PROJECT", "Only .opju source projects can be replaced"
            )
        try:
            before = _project_file_metadata(source)
        except OSError as exc:
            return ResultEnvelope.fail(_exception_error_code(exc), str(exc))
        if before["sha256"] != expected_digest:
            return ResultEnvelope.fail(
                "SOURCE_CHANGED",
                "The source project SHA-256 no longer matches the explicitly authorized version",
                data={
                    "source_path": str(source),
                    "actual": before,
                    "expected_sha256": expected_digest,
                },
            )

        token = uuid4().hex[:12]
        candidate = source.with_name(f".{source.stem}.codex-candidate-{token}{source.suffix}")
        backup = source.with_name(f".{source.stem}.codex-backup-{token}{source.suffix}")

        def prepare_candidate() -> dict[str, Any]:
            app = self._require_app()
            fingerprint_before = _project_structure_fingerprint(app)
            run = getattr(app, "Run", None)
            if callable(run) and run() is False:
                raise ProjectSaveUnconfirmedError(
                    "Origin did not finish pending recalculation before candidate save"
                )
            saved = app.Save(str(candidate))
            if saved not in (True, 1):
                raise ProjectSaveUnconfirmedError(
                    f"Origin did not explicitly confirm the candidate save: {candidate}"
                )
            if not validate_project_artifact(candidate):
                raise ProjectSaveUnconfirmedError(
                    f"Origin did not create a plausibly sized candidate project: {candidate}"
                )
            modified = _safe_attr(app, "IsModified")
            if modified not in (None, False, 0):
                raise ProjectSaveUnconfirmedError(
                    "Origin still reports unsaved changes after candidate save"
                )
            if app.NewProject() not in (True, 1):
                raise ProjectCloseUnconfirmedError(
                    "Origin could not release the saved candidate before verification"
                )
            self._project_path = None
            try:
                loaded = app.Load(str(candidate), False)
                if loaded not in (True, 1):
                    raise ProjectSaveUnconfirmedError(
                        f"Origin could not reopen the saved candidate: {candidate}"
                    )
                fingerprint_after = _project_structure_fingerprint(app)
                if fingerprint_after != fingerprint_before:
                    raise ProjectSaveUnconfirmedError(
                        "The reopened candidate project structure differs from the active project"
                    )
            finally:
                if app.NewProject() not in (True, 1):
                    raise ProjectCloseUnconfirmedError(
                        "Origin could not release the verified candidate project"
                    )
                self._project_path = None
            return {
                "candidate": _project_file_metadata(candidate),
                "fingerprint": fingerprint_after,
            }

        prepared = self._submit(prepare_candidate)
        if not prepared.success:
            failed_artifacts = (
                [Artifact(str(candidate), "origin_project_candidate")]
                if candidate.is_file()
                else []
            )
            return replace(prepared, artifacts=failed_artifacts)

        candidate_metadata = prepared.data["candidate"]
        artifacts: list[Artifact] = []

        def rollback_failed_commit(
            reason: str,
            *,
            after: dict[str, Any] | None = None,
        ) -> ResultEnvelope:
            recovery_artifacts: list[Artifact] = []
            recovery_warnings: list[str] = []
            try:
                try:
                    shutil.copy2(source, candidate)
                except OSError as preserve_error:
                    recovery_warnings.append(
                        f"Could not preserve the failed replacement candidate: {preserve_error}"
                    )
                os.replace(backup, source)
            except OSError as rollback_error:
                if candidate.is_file():
                    recovery_artifacts.append(Artifact(str(candidate), "origin_project_candidate"))
                if backup.is_file():
                    recovery_artifacts.append(Artifact(str(backup), "origin_project_backup"))
                return ResultEnvelope.fail(
                    "SOURCE_REPLACE_ROLLBACK_FAILED",
                    f"{reason}; rollback also failed: {rollback_error}",
                    data={
                        "source_path": str(source),
                        "candidate": candidate_metadata,
                        "before": before,
                        "after": after,
                        "backup_path": str(backup),
                    },
                    warnings=recovery_warnings,
                    artifacts=recovery_artifacts,
                    duration_ms=prepared.duration_ms,
                )
            restored_signature = project_signature(source)
            if restored_signature is None or restored_signature[2] != before["sha256"]:
                if candidate.is_file():
                    recovery_artifacts.append(Artifact(str(candidate), "origin_project_candidate"))
                return ResultEnvelope.fail(
                    "SOURCE_REPLACE_ROLLBACK_FAILED",
                    f"{reason}; rollback returned but the authorized source hash was not restored",
                    data={
                        "source_path": str(source),
                        "candidate": candidate_metadata,
                        "before": before,
                        "after": after,
                    },
                    warnings=recovery_warnings,
                    artifacts=recovery_artifacts,
                    duration_ms=prepared.duration_ms,
                )
            if candidate.is_file():
                recovery_artifacts.append(Artifact(str(candidate), "origin_project_candidate"))
            return ResultEnvelope.fail(
                "SOURCE_REPLACE_VALIDATION_FAILED",
                f"{reason}; the authorized source was restored from its verified backup",
                data={
                    "source_path": str(source),
                    "candidate": candidate_metadata,
                    "before": before,
                    "after": after,
                    "rollback_confirmed": True,
                },
                warnings=recovery_warnings,
                artifacts=recovery_artifacts,
                duration_ms=prepared.duration_ms,
            )

        try:
            current = _project_file_metadata(source)
            if current != before:
                raise SourceOverwriteError(
                    "The source project changed after candidate verification; replacement was cancelled"
                )
            shutil.copy2(source, backup)
            backup_metadata = _project_file_metadata(backup)
            if backup_metadata["sha256"] != before["sha256"]:
                raise OSError("The source backup SHA-256 does not match the authorized source")
            if _project_file_metadata(source) != before:
                raise SourceOverwriteError(
                    "The source project changed while its backup was being prepared"
                )
            os.replace(candidate, source)
            try:
                after = _project_file_metadata(source)
            except OSError as verification_error:
                return rollback_failed_commit(
                    f"Replacement metadata validation failed: {verification_error}"
                )
            if after["sha256"] != candidate_metadata["sha256"]:
                return rollback_failed_commit(
                    "Replacement SHA-256 did not match the verified candidate",
                    after=after,
                )
            new_identity = _file_identity(source)
            if new_identity is not None:
                self._protected_source_identities.add(new_identity)
            backup_identity = _file_identity(backup)
            if backup_identity is not None:
                self._protected_source_identities.add(backup_identity)
            artifacts.append(Artifact(str(source), "origin_project"))
            if keep_backup:
                artifacts.append(Artifact(str(backup), "origin_project_backup"))
            else:
                try:
                    backup.unlink()
                except OSError as cleanup_error:
                    artifacts.append(Artifact(str(backup), "origin_project_backup"))
                    cleanup_warning = f"Replacement succeeded but the backup could not be removed: {cleanup_error}"
                else:
                    cleanup_warning = None
            return ResultEnvelope.ok(
                {
                    "source_path": str(source),
                    "candidate_path": str(candidate),
                    "backup_path": str(backup) if backup.is_file() else None,
                    "before": before,
                    "after": after,
                    "candidate": candidate_metadata,
                    "candidate_reopen_verified": True,
                    "structural_fingerprint_match": True,
                    "atomic_replace": True,
                    "replacement_method": "os.replace_same_directory",
                    "active_project_open": False,
                },
                warnings=[
                    "The verified candidate replaced the authorized source; Origin is now on a blank project",
                    *([cleanup_warning] if not keep_backup and cleanup_warning else []),
                ],
                artifacts=artifacts,
                duration_ms=prepared.duration_ms,
            )
        except SourceOverwriteError as exc:
            if candidate.is_file():
                artifacts.append(Artifact(str(candidate), "origin_project_candidate"))
            if backup.is_file():
                artifacts.append(Artifact(str(backup), "origin_project_backup"))
            return ResultEnvelope.fail(
                "SOURCE_CHANGED",
                str(exc),
                data={"source_path": str(source), "before": before},
                artifacts=artifacts,
            )
        except OSError as exc:
            if candidate.is_file():
                artifacts.append(Artifact(str(candidate), "origin_project_candidate"))
            if backup.is_file():
                artifacts.append(Artifact(str(backup), "origin_project_backup"))
            return ResultEnvelope.fail(
                _exception_error_code(exc),
                str(exc),
                data={"source_path": str(source), "before": before},
                artifacts=artifacts,
            )

    @_serialized_operation
    def list_objects(self) -> ResultEnvelope:
        def describe() -> dict[str, Any]:
            app = self._require_app()
            worksheet_catalog = _worksheet_column_catalog(app)
            pages: list[dict[str, Any]] = []
            worksheets: list[dict[str, Any]] = []
            graph_layers: list[dict[str, Any]] = []
            matrix_sheets: list[dict[str, Any]] = []
            data_sources: list[dict[str, Any]] = []
            seen: set[str] = set()
            typed = (
                ("WorksheetPages", "worksheet_page"),
                ("GraphPages", "graph_page"),
                ("MatrixPages", "matrix_page"),
            )
            for collection_name, kind in typed:
                for page in _required_collection_items(_required_attr(app, collection_name)):
                    name = str(_safe_attr(page, "Name", ""))
                    long_name = str(_safe_attr(page, "LongName", name))
                    key = name or long_name
                    if key in seen:
                        continue
                    seen.add(key)
                    layers: list[dict[str, Any]] = []
                    for layer_position, raw_layer in enumerate(
                        _required_collection_items(_required_attr(page, "Layers"))
                    ):
                        layer_name = str(_safe_attr(raw_layer, "Name", ""))
                        layer = raw_layer
                        try:
                            if kind == "graph_page":
                                layer = (
                                    app.FindGraphLayer(f"[{name}]{layer_position + 1}") or raw_layer
                                )
                            elif kind == "worksheet_page" and layer_name:
                                layer = app.FindWorksheet(f"[{name}]{layer_name}") or raw_layer
                            elif kind == "matrix_page" and layer_name:
                                layer = app.FindMatrixSheet(f"[{name}]{layer_name}") or raw_layer
                        except Exception:
                            layer = raw_layer
                        if kind == "graph_page":
                            layer_reference = f"[{name}]{layer_position + 1}"
                        else:
                            layer_reference = f"[{name}]{layer_name}"
                        if kind == "worksheet_page":
                            column_collection = _required_attr(layer, "Columns") or _required_attr(
                                layer, "DataObjectBases"
                            )
                            column_items = _required_collection_items(column_collection)
                        else:
                            column_collection = _safe_attr(layer, "Columns") or _safe_attr(
                                layer, "DataObjectBases"
                            )
                            column_items = _collection_items(column_collection)
                        columns = [
                            {
                                "index": _safe_attr(column, "Index"),
                                "name": str(_safe_attr(column, "Name", "")),
                                "long_name": str(_safe_attr(column, "LongName", "")),
                                "units": str(_safe_attr(column, "Units", "")),
                                "comments": str(_safe_attr(column, "Comments", "")),
                                "plot_designation": _safe_attr(column, "PlotDesignation"),
                            }
                            for column in column_items
                        ]
                        layer_descriptor = {
                            "id": layer_reference,
                            "ref": layer_reference,
                            "page_name": name,
                            "name": layer_name,
                            "long_name": str(_safe_attr(layer, "LongName", "")),
                            "index": _safe_attr(layer, "Index"),
                            "rows": _safe_attr(layer, "Rows"),
                            "cols": _safe_attr(layer, "Cols"),
                            "columns": columns,
                        }
                        layers.append(layer_descriptor)
                        if kind == "worksheet_page":
                            worksheets.append(layer_descriptor)
                        elif kind == "graph_page":
                            graph_layers.append(layer_descriptor)
                        elif kind == "matrix_page":
                            matrix_sheets.append(layer_descriptor)
                        for source_collection in ("DataPlots", "Columns", "DataObjectBases"):
                            if source_collection == "DataPlots" and kind == "graph_page":
                                source_items = _required_collection_items(
                                    _required_attr(layer, source_collection)
                                )
                            else:
                                source_items = _collection_items(
                                    _safe_attr(layer, source_collection)
                                )
                            for source_position, source in enumerate(source_items, start=1):
                                source_name = str(_safe_attr(source, "Name", ""))
                                source_descriptor = {
                                    "id": f"{layer_reference}:{source_collection}:{source_name}",
                                    "page_name": name,
                                    "layer_name": layer_name,
                                    "collection": source_collection,
                                    "name": source_name,
                                    "type": str(_safe_attr(source, "TypeName", "")),
                                    "range": str(_safe_attr(source, "Range", "")),
                                }
                                if source_collection == "DataPlots":
                                    source_descriptor = _describe_data_plot(
                                        app,
                                        layer,
                                        source,
                                        source_descriptor,
                                        graph_name=name,
                                        layer_position=layer_position + 1,
                                        plot_index=source_position,
                                        catalog=worksheet_catalog,
                                    )
                                data_sources.append(source_descriptor)
                    pages.append(
                        {
                            "id": f"{kind}:{name or long_name}",
                            "ref": name,
                            "kind": kind,
                            "name": name,
                            "long_name": long_name,
                            "type": str(_safe_attr(page, "Type", _safe_attr(page, "TypeName", ""))),
                            "pe_path": str(_safe_attr(page, "PEPath", "")),
                            "layers": layers,
                        }
                    )
            return {
                "pages": pages,
                "workbooks": [page for page in pages if page["kind"] == "worksheet_page"],
                "worksheets": worksheets,
                "graphs": [page for page in pages if page["kind"] == "graph_page"],
                "graph_layers": graph_layers,
                "matrices": [page for page in pages if page["kind"] == "matrix_page"],
                "matrix_sheets": matrix_sheets,
                "data_sources": data_sources,
            }

        return self._submit(describe, retryable=True)
