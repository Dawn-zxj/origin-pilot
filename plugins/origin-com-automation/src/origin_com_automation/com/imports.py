"""Data connectors and snapshot imports."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unicodedata
from typing import Any

from ..contracts import Artifact, ResultEnvelope
from ..data_inspection import read_source
from ..objects.connectors import (
    build_connector_plan,
    connector_header_state,
    connector_options_with_header,
    connector_type_for_source,
)
from ..objects.validation import ObjectPlanError
from ..utils.hashing import sha256_file
from .constants import ORIGIN_CREATE_HIDDEN, ORIGIN_PAGE_WORKSHEET
from .project_support import (
    safe_attr as _safe_attr,
    safe_call as _safe_call,
)
from .runtime import _exception_error_code, _owned_operation, _serialized_operation
from .worksheet_io import (
    _column_variant_values,
    _flush_auto_recalculation,
    _resolve_worksheet,
    _set_column_data_format,
    _system_worksheet_template,
    _worksheet_column,
)
from .worksheet_support import (
    cells_equal as _cells_equal,
    column_profile as _column_profile,
    is_missing_cell as _is_missing_cell,
    normalize_cell as _normalize_cell,
)
from .worksheets import WorksheetOperations


def _display_width(label: str, values: list[Any]) -> int:
    """Approximate character widths without scanning a large column a second time."""

    def length(value: Any) -> int:
        return sum(
            2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(value)[:42]
        )

    sample = values[:: max(1, len(values) // 64)] + values[-1:]
    return min(42, max(14, length(label) + 3, *(length(v) + 2 for v in sample)))


def _layout_import(sheet: Any, columns: list[list[Any]], labels: list[str] | None) -> dict:
    """Only new books: show the page inside Origin, never reveal the background app."""
    widths = [
        _display_width(labels[i] if labels and i < len(labels) else "", values)
        for i, values in enumerate(columns)
    ]
    try:
        page = sheet.Parent
        page.Show = 1
        commands = ["wks.labels(LUC);"]
        commands.extend(f"wks.col{i}.width={width};" for i, width in enumerate(widths, 1))
        for offset in range(0, len(commands), 48):
            if sheet.Execute("".join(commands[offset : offset + 48])) in (0, False):
                raise ValueError("Worksheet layout command rejected")
        return {"applied": True, "widths": widths, "page_visible": bool(page.Show)}
    except Exception as exc:
        # Formatting is optional on older COM servers. Data validation already passed.
        return {"applied": False, "reason": str(exc)}


def _finish_import(
    data: dict,
    sheet: Any,
    columns: list[list[Any]],
    labels: list[str] | None,
    target_mode: str,
) -> ResultEnvelope:
    warnings = []
    if target_mode == "new_workbook":
        layout = _layout_import(sheet, columns, labels)
        data["layout"] = layout
        if not layout["applied"] or not layout["page_visible"]:
            warnings.append(
                "Imported values verified. Check worksheet visibility and column widths."
            )
    return ResultEnvelope.ok(data, warnings=warnings)


def _verify_import_columns(
    sheet: Any, source_columns: list[list[Any]], column_labels: list[str] | None
) -> tuple[list[dict[str, Any]], list[int], list[int], list[int]]:
    profiles: list[dict[str, Any]] = []
    mismatched_columns: list[int] = []
    empty_destination_columns: list[int] = []
    label_mismatches: list[int] = []
    for index, source_values in enumerate(source_columns):
        target_column = _worksheet_column(sheet, index)
        destination_values = _column_variant_values(target_column, 0, len(source_values) - 1)
        destination_values = destination_values[: len(source_values)] + [None] * max(
            0, len(source_values) - len(destination_values)
        )
        source_profile = _column_profile(source_values)
        destination_profile = _column_profile(destination_values)
        value_mismatches = [
            row_index
            for row_index, (expected, actual) in enumerate(
                zip(source_values, destination_values, strict=True)
            )
            if not _cells_equal(expected, actual)
        ]
        if value_mismatches:
            mismatched_columns.append(index)
        if source_profile["non_empty_count"] > 0 and destination_profile["non_empty_count"] == 0:
            empty_destination_columns.append(index)
        expected_label = (
            column_labels[index] if column_labels and index < len(column_labels) else ""
        )
        actual_label = str(_safe_attr(target_column, "LongName", ""))
        if expected_label and actual_label != expected_label:
            label_mismatches.append(index)
        non_empty_values = [
            _normalize_cell(value) for value in destination_values if not _is_missing_cell(value)
        ]
        profiles.append(
            {
                "index": index,
                "name": str(_safe_attr(target_column, "Name", "")),
                "label": actual_label,
                "data_format": _safe_attr(target_column, "DataFormat"),
                "source": source_profile,
                "destination": destination_profile,
                "first_value": (non_empty_values[0] if non_empty_values else None),
                "last_value": (non_empty_values[-1] if non_empty_values else None),
                "mismatch_rows": value_mismatches[:10],
            }
        )
    return profiles, mismatched_columns, empty_destination_columns, label_mismatches


class ImportOperations(WorksheetOperations):
    @_serialized_operation
    def manage_connector(
        self,
        *,
        action: str,
        worksheet_ref: str,
        source: str | None = None,
        connector_type: str | None = None,
        keep_connector: bool = True,
        keep_data: bool | None = None,
        selection: str | None = None,
        has_header: bool | None = None,
    ) -> ResultEnvelope:
        if action != "info":
            guard = self._guard_mutation()
            if guard:
                return guard
        try:
            plan = build_connector_plan(
                action=action,
                worksheet_ref=worksheet_ref,
                source=source,
                connector_type=connector_type,
                keep_connector=keep_connector,
                keep_data=keep_data,
                selection=selection,
                has_header=has_header,
            )
        except ObjectPlanError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def execute() -> ResultEnvelope:
            app = self._require_app()
            sheet = _resolve_worksheet(app, plan.worksheet_ref)
            connector = _safe_attr(sheet, "Connector")
            if connector is None:
                required_methods = (
                    "DoMethod",
                    "Execute",
                    "GetNumProp",
                    "GetStrProp",
                    "SetStrProp",
                )
                if not all(callable(getattr(sheet, name, None)) for name in required_methods):
                    return ResultEnvelope.fail(
                        "CONNECTOR_INTERFACE_UNAVAILABLE",
                        "This Origin worksheet does not expose Data Connector COM methods",
                    )
                connected = bool(sheet.GetNumProp("HasDC"))
                if plan.action == "create":
                    sheet.DoMethod("DC.Allow", "2")
                    add_result = sheet.Execute(f"wbook.dc.add({plan.connector_type})")
                    if add_result is False or add_result == 0:
                        return ResultEnvelope.fail(
                            "CONNECTOR_ACTION_REJECTED",
                            "Origin rejected Data Connector creation",
                        )
                    sheet.SetStrProp("DC.Source", str(plan.source))
                    if plan.selection is not None:
                        selection_result = sheet.SetStrProp("DC.Sel", plan.selection)
                        if selection_result is False or selection_result == 0:
                            return ResultEnvelope.fail(
                                "CONNECTOR_OPTIONS_UNCONFIRMED",
                                "Origin rejected the requested connector selection",
                            )
                    if plan.has_header is not None:
                        try:
                            options = connector_options_with_header(
                                str(sheet.GetStrProp("DC.Optn") or ""),
                                connector_type=str(plan.connector_type),
                                has_header=plan.has_header,
                            )
                        except ObjectPlanError as exc:
                            return ResultEnvelope.fail("CONNECTOR_OPTIONS_UNAVAILABLE", str(exc))
                        options_result = sheet.SetStrProp("DC.Optn", options)
                        if options_result is False or options_result == 0:
                            return ResultEnvelope.fail(
                                "CONNECTOR_OPTIONS_UNCONFIRMED",
                                "Origin rejected the requested connector header policy",
                            )
                    previous_sparklines = _safe_call(app, "LTVar", "@IMPS", default=None)
                    _safe_call(app, "Execute", "@IMPS=0;", default=None)
                    try:
                        sheet.DoMethod("DC.Import", "")
                    finally:
                        if previous_sparklines is not None:
                            _safe_call(
                                app,
                                "Execute",
                                f"@IMPS={int(previous_sparklines)};",
                                default=None,
                            )
                    connected = bool(sheet.GetNumProp("HasDC"))
                elif plan.action == "refresh":
                    if not connected:
                        return ResultEnvelope.fail(
                            "CONNECTOR_NOT_FOUND",
                            f"Worksheet has no Data Connector: {plan.worksheet_ref}",
                        )
                    previous_sparklines = _safe_call(app, "LTVar", "@IMPS", default=None)
                    _safe_call(app, "Execute", "@IMPS=0;", default=None)
                    try:
                        sheet.DoMethod("DC.Import", "")
                    finally:
                        if previous_sparklines is not None:
                            _safe_call(
                                app,
                                "Execute",
                                f"@IMPS={int(previous_sparklines)};",
                                default=None,
                            )
                elif plan.action == "disconnect":
                    if not connected:
                        return ResultEnvelope.fail(
                            "CONNECTOR_NOT_FOUND",
                            f"Worksheet has no Data Connector: {plan.worksheet_ref}",
                        )
                    remove_result = sheet.Execute("wbook.dc.remove();")
                    if remove_result is False or remove_result == 0:
                        return ResultEnvelope.fail(
                            "CONNECTOR_ACTION_REJECTED",
                            "Origin rejected Data Connector removal",
                        )
                    connected = bool(sheet.GetNumProp("HasDC"))
                actual_source = str(sheet.GetStrProp("DC.Source") or "")
                actual_selection = str(sheet.GetStrProp("DC.Sel") or "")
                actual_options = str(sheet.GetStrProp("DC.Optn") or "")
                # Origin saves links relative to the open OPJU, not the MCP working directory.
                resolved_source = Path(actual_source)
                if self._project_path and not resolved_source.is_absolute():
                    resolved_source = self._project_path.parent / resolved_source
                if plan.action == "create" and resolved_source.resolve() != plan.source:
                    return ResultEnvelope.fail(
                        "CONNECTOR_CREATE_UNCONFIRMED",
                        "Data Connector source readback did not match",
                        data={"source": actual_source, "connected": connected},
                    )
                if plan.action == "create" and not connected:
                    return ResultEnvelope.fail(
                        "CONNECTOR_CREATE_UNCONFIRMED",
                        "Worksheet did not report an active Data Connector",
                    )
                if (
                    plan.action == "create"
                    and plan.selection is not None
                    and actual_selection != plan.selection
                ):
                    return ResultEnvelope.fail(
                        "CONNECTOR_OPTIONS_UNCONFIRMED",
                        "Data Connector selection readback did not match",
                        data={"expected": plan.selection, "actual": actual_selection},
                    )
                actual_has_header = None
                if plan.action == "create" and plan.has_header is not None:
                    try:
                        actual_has_header = connector_header_state(
                            actual_options, connector_type=str(plan.connector_type)
                        )
                    except ObjectPlanError as exc:
                        return ResultEnvelope.fail("CONNECTOR_OPTIONS_UNCONFIRMED", str(exc))
                    if actual_has_header is not plan.has_header:
                        return ResultEnvelope.fail(
                            "CONNECTOR_OPTIONS_UNCONFIRMED",
                            "Data Connector header policy readback did not match",
                        )
                if plan.action == "disconnect" and connected:
                    return ResultEnvelope.fail(
                        "CONNECTOR_DISCONNECT_UNCONFIRMED",
                        "Data Connector remained active after removal",
                    )
                parent = _safe_attr(sheet, "Parent")
                page_name = str(_safe_attr(parent, "Name", "") or "")
                sheet_name = str(_safe_attr(sheet, "Name", "") or "")
                actual_worksheet_ref = (
                    f"[{page_name}]{sheet_name}" if page_name and sheet_name else plan.worksheet_ref
                )
                connector_type_value = str(
                    _safe_call(parent, "GetStrProp", "DC.Type", default="") or ""
                )
                auto_recalculation_flushed = None
                if plan.action in {"create", "refresh"}:
                    auto_recalculation_flushed = _flush_auto_recalculation(app)
                    if auto_recalculation_flushed is False:
                        return ResultEnvelope.fail(
                            "AUTO_RECALCULATION_UNCONFIRMED",
                            "Origin imported the connector data but rejected pending auto recalculation",
                            data={
                                "action": plan.action,
                                "worksheet_ref": actual_worksheet_ref,
                                "connected": connected,
                            },
                        )
                return ResultEnvelope.ok(
                    {
                        "action": plan.action,
                        "requested_worksheet_ref": plan.worksheet_ref,
                        "worksheet_ref": actual_worksheet_ref,
                        "source": actual_source or None,
                        "connector_type": connector_type_value or plan.connector_type,
                        "connected": connected,
                        "refresh_count": int(_safe_attr(sheet, "refreshes", 0) or 0),
                        "keep_data": plan.keep_data,
                        "selection": actual_selection or None,
                        "has_header": actual_has_header,
                        "interface": "labtalk_data_connector",
                        "auto_recalculation_flushed": auto_recalculation_flushed,
                    }
                )
            if plan.action == "create":
                result = connector.Connect(
                    str(plan.source), plan.connector_type, plan.keep_connector
                )
            elif plan.action == "refresh":
                result = connector.Refresh()
            elif plan.action == "disconnect":
                result = connector.Disconnect(bool(plan.keep_data))
            else:
                result = True
            if result is False or result == 0:
                return ResultEnvelope.fail(
                    "CONNECTOR_ACTION_REJECTED",
                    f"Origin rejected connector {plan.action}",
                )
            connected = bool(
                _safe_attr(connector, "Connected", _safe_attr(connector, "connected", False))
            )
            actual_source = str(
                _safe_attr(connector, "Source", _safe_attr(connector, "source", ""))
            )
            if plan.action == "create" and Path(actual_source).resolve() != plan.source:
                return ResultEnvelope.fail(
                    "CONNECTOR_CREATE_UNCONFIRMED",
                    "Connector source readback did not match",
                    data={"source": actual_source, "connected": connected},
                )
            if plan.action == "disconnect" and connected:
                return ResultEnvelope.fail(
                    "CONNECTOR_DISCONNECT_UNCONFIRMED",
                    "Connector remained connected after disconnect",
                )
            auto_recalculation_flushed = None
            if plan.action in {"create", "refresh"}:
                auto_recalculation_flushed = _flush_auto_recalculation(app)
                if auto_recalculation_flushed is False:
                    return ResultEnvelope.fail(
                        "AUTO_RECALCULATION_UNCONFIRMED",
                        "Origin refreshed the connector but rejected pending auto recalculation",
                        data={
                            "action": plan.action,
                            "worksheet_ref": plan.worksheet_ref,
                            "connected": connected,
                        },
                    )
            return ResultEnvelope.ok(
                {
                    "action": plan.action,
                    "worksheet_ref": plan.worksheet_ref,
                    "source": actual_source or None,
                    "connector_type": str(
                        _safe_attr(connector, "Type", _safe_attr(connector, "type", ""))
                    )
                    or None,
                    "connected": connected,
                    "refresh_count": int(_safe_attr(connector, "refreshes", 0) or 0),
                    "keep_data": plan.keep_data,
                    "auto_recalculation_flushed": auto_recalculation_flushed,
                }
            )

        return self._submit(
            execute,
            retryable=plan.action == "info",
            stage=f"connector_{plan.action}",
        )

    @_owned_operation
    def import_data(
        self,
        *,
        file_path: str,
        worksheet_name: str | None = None,
        sheet_name: str | None = None,
        has_header: bool | None = None,
        target_mode: str = "new_workbook",
        source_mode: str = "linked",
    ) -> ResultEnvelope:
        if target_mode not in {"new_workbook", "existing_worksheet"}:
            return ResultEnvelope.fail(
                "INVALID_IMPORT_TARGET_MODE",
                "target_mode must be new_workbook or existing_worksheet",
            )
        if source_mode not in {"linked", "snapshot"}:
            return ResultEnvelope.fail(
                "INVALID_IMPORT_SOURCE_MODE",
                "source_mode must be linked or snapshot",
            )
        source = Path(file_path).expanduser().resolve()
        if not source.is_file():
            return ResultEnvelope.fail("INPUT_NOT_FOUND", f"Data file does not exist: {source}")
        try:
            source_sha256 = sha256_file(source)
        except OSError as exc:
            return ResultEnvelope.fail(
                _exception_error_code(exc),
                f"Data source could not be read: {source}",
            )
        if source.suffix.lower() not in {
            ".xlsx",
            ".xlsm",
            ".xls",
            ".csv",
            ".tsv",
            ".txt",
        }:
            return ResultEnvelope.fail(
                "UNSUPPORTED_INPUT", f"Unsupported data file: {source.suffix}"
            )
        try:
            table = read_source(source, sheet_name, has_header)
        except Exception as exc:
            return ResultEnvelope.fail("INPUT_PARSE_FAILED", str(exc))
        rectangular = table.rows
        if not rectangular or not rectangular[0]:
            return ResultEnvelope.fail(
                "EMPTY_INPUT", "No data rows remain after reading the header"
            )
        selected_sheet = table.sheet if source.suffix.lower().startswith(".xls") else None
        column_labels = table.labels
        width = len(rectangular[0])
        target_name = worksheet_name or source.stem
        source_columns = [list(values) for values in zip(*rectangular, strict=True)]

        if source_mode == "linked":
            try:
                connector_type = connector_type_for_source(source)
            except ObjectPlanError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))

            def prepare_linked_target() -> dict[str, Any]:
                app = self._require_app()
                page = None
                created_name: str | None = None
                template_name = None
                system_template = False
                if target_mode == "new_workbook":
                    template_name, system_template = _system_worksheet_template(app)
                    created_name = app.CreatePage(
                        ORIGIN_PAGE_WORKSHEET,
                        target_name,
                        template_name,
                        ORIGIN_CREATE_HIDDEN,
                    )
                    sheet = app.FindWorksheet(created_name)
                    worksheet_pages = _safe_attr(app, "WorksheetPages")
                    if worksheet_pages is not None:
                        try:
                            page = worksheet_pages.Item(created_name)
                        except Exception:
                            page = None
                else:
                    sheet = _resolve_worksheet(app, target_name)
                if sheet is None:
                    raise LookupError(f"Origin worksheet was not created: {target_name}")
                sheet_name_actual = str(_safe_attr(sheet, "Name", "Sheet1"))
                page_name = str(created_name or target_name)
                worksheet_ref = f"[{page_name}]{sheet_name_actual}" if created_name else target_name
                if target_mode == "new_workbook":
                    try:
                        sheet.LongName = ""
                    except Exception:
                        pass
                    if page is not None:
                        try:
                            page.LongName = target_name
                        except Exception:
                            pass
                return {
                    "worksheet_ref": worksheet_ref,
                    "workbook": page_name if created_name else None,
                    "worksheet_name": sheet_name_actual,
                    "template_reset": {
                        "applied": target_mode == "new_workbook",
                        "template_name": template_name,
                        "system_template": system_template,
                        "data_connection_reset": "new_linked_connector",
                    },
                }

            prepared = self._submit(prepare_linked_target, stage="prepare_linked_import")
            if not prepared.success:
                return prepared
            connector_result = self.manage_connector(
                action="create",
                worksheet_ref=str(prepared.data["worksheet_ref"]),
                source=str(source),
                connector_type=connector_type,
                keep_connector=True,
                selection=selected_sheet,
                has_header=column_labels is not None,
            )
            if not connector_result.success:
                return ResultEnvelope.fail(
                    connector_result.error_code or "CONNECTOR_IMPORT_UNCONFIRMED",
                    connector_result.error_message
                    or "Origin Data Connector import could not be confirmed",
                    data={
                        "source_mode": "linked",
                        "worksheet_ref": prepared.data["worksheet_ref"],
                        "connector": connector_result.data,
                    },
                    warnings=connector_result.warnings,
                )
            actual_ref = str(
                connector_result.data.get("worksheet_ref") or prepared.data["worksheet_ref"]
            )

            try:
                current_source_sha256 = sha256_file(source)
            except OSError:
                return ResultEnvelope.fail(
                    "DATA_SOURCE_UNAVAILABLE",
                    "Linked source became unavailable during import; cached Origin data was preserved",
                    data={
                        "source_mode": "linked",
                        "worksheet_ref": actual_ref,
                        "cached_data_preserved": True,
                    },
                )
            if current_source_sha256 != source_sha256:
                return ResultEnvelope.fail(
                    "DATA_SOURCE_CHANGED_DURING_IMPORT",
                    "Linked source changed before import validation completed",
                    data={
                        "source_mode": "linked",
                        "worksheet_ref": actual_ref,
                        "expected_source_sha256": source_sha256,
                        "actual_source_sha256": current_source_sha256,
                        "cached_data_preserved": True,
                    },
                )

            def validate_linked_import() -> ResultEnvelope:
                app = self._require_app()
                sheet = _resolve_worksheet(app, actual_ref)
                (
                    profiles,
                    mismatched_columns,
                    empty_destination_columns,
                    label_mismatches,
                ) = _verify_import_columns(sheet, source_columns, column_labels)
                data = {
                    "worksheet": target_name,
                    "worksheet_ref": actual_ref,
                    "workbook": prepared.data.get("workbook"),
                    "worksheet_name": str(_safe_attr(sheet, "Name", "")),
                    "rows": len(rectangular),
                    "columns": width,
                    "column_labels": column_labels,
                    "header_mode": "explicit" if has_header is not None else "auto",
                    "target_mode": target_mode,
                    "source_mode": "linked",
                    "source_sha256": source_sha256,
                    "connector": {
                        key: connector_result.data.get(key)
                        for key in (
                            "worksheet_ref",
                            "source",
                            "connector_type",
                            "connected",
                            "refresh_count",
                            "selection",
                            "has_header",
                            "interface",
                            "auto_recalculation_flushed",
                        )
                    },
                    "column_profiles": profiles,
                    "non_empty_count": sum(
                        item["destination"]["non_empty_count"] for item in profiles
                    ),
                    "template_reset": prepared.data.get("template_reset"),
                    "cached_data_preserved": True,
                    "stage": "validate_linked_import",
                }
                if empty_destination_columns:
                    return ResultEnvelope.fail(
                        "IMPORT_DATA_LOSS",
                        "One or more populated source columns became empty in Origin",
                        data={**data, "failed_columns": empty_destination_columns},
                    )
                if mismatched_columns or label_mismatches:
                    return ResultEnvelope.fail(
                        "CONNECTOR_IMPORT_UNCONFIRMED",
                        "Connected Origin worksheet did not match the selected source data",
                        data={
                            **data,
                            "failed_columns": mismatched_columns,
                            "label_mismatches": label_mismatches,
                        },
                    )
                return _finish_import(data, sheet, source_columns, column_labels, target_mode)

            linked_result = self._submit(validate_linked_import, stage="validate_linked_import")
            if not linked_result.success:
                return linked_result
            return ResultEnvelope.ok(
                linked_result.data,
                artifacts=[Artifact(str(source), "linked_input_data")],
                duration_ms=linked_result.duration_ms,
                warnings=linked_result.warnings,
            )

        # Existing sheets use the same read/merge/verify path as explicit patches.
        patched = None
        if target_mode == "existing_worksheet":
            patched = self.write_worksheet(target_name, rectangular)
            if not patched.success:
                return patched

        def import_rows() -> ResultEnvelope:
            app = self._require_app()
            created_name: str | None = None
            page = None
            template_name = None
            system_template = False
            if target_mode == "new_workbook":
                template_name, system_template = _system_worksheet_template(app)
                created_name = app.CreatePage(
                    ORIGIN_PAGE_WORKSHEET,
                    target_name,
                    template_name,
                    ORIGIN_CREATE_HIDDEN,
                )
                sheet = app.FindWorksheet(created_name)
                worksheet_pages = _safe_attr(app, "WorksheetPages")
                if worksheet_pages is not None:
                    try:
                        page = worksheet_pages.Item(created_name)
                    except Exception:
                        page = None
            else:
                sheet = _resolve_worksheet(app, target_name)
            if sheet is None:
                raise LookupError(f"Origin worksheet was not created: {target_name}")

            sheet_name_actual = str(_safe_attr(sheet, "Name", "Sheet1"))
            page_name = str(created_name or target_name)
            worksheet_ref = f"[{page_name}]{sheet_name_actual}" if created_name else target_name
            template_reset = {
                "applied": target_mode == "new_workbook",
                "initial_rows": int(_safe_attr(sheet, "Rows", 0) or 0),
                "initial_columns": int(_safe_attr(sheet, "Cols", 0) or 0),
                "initial_sheet_long_name": str(_safe_attr(sheet, "LongName", "")),
                "initial_page_long_name": str(_safe_attr(page, "LongName", "")) if page else None,
                "template_name": template_name,
                "system_template": system_template,
                "data_connection_reset": (
                    "system_installation_template_bypass"
                    if system_template
                    else "fallback_template_with_strict_readback"
                ),
            }

            labels_applied = 0
            if patched is not None:
                set_data_returns = [patched.data["set_data_return"]]
            else:
                self._current_stage = "write"
                try:
                    set_result = sheet.SetData(rectangular, 0, 0)
                except Exception as exc:
                    return ResultEnvelope.fail(
                        "IMPORT_WRITE_FAILED",
                        f"Origin worksheet block write failed: {exc}",
                        data={
                            "worksheet": target_name,
                            "worksheet_ref": worksheet_ref,
                            "stage": "write",
                            "template_reset": template_reset,
                        },
                    )
                set_data_returns: list[Any] = [set_result]
                if set_result is False or (
                    isinstance(set_result, int)
                    and not isinstance(set_result, bool)
                    and set_result == 0
                ):
                    return ResultEnvelope.fail(
                        "IMPORT_WRITE_REJECTED",
                        "Origin explicitly rejected Worksheet.SetData during import",
                        data={
                            "worksheet": target_name,
                            "worksheet_ref": worksheet_ref,
                            "stage": "write",
                            "set_data_returns": set_data_returns,
                            "template_reset": template_reset,
                        },
                    )

            # Apply the exact final dimensions and metadata only after the
            # successful block write. Origin can lock or invalidate a fresh
            # sheet's storage when formats/dimensions are changed first.
            if target_mode == "new_workbook":
                sheet.Cols = width
                sheet.Rows = len(rectangular)
                try:
                    sheet.LongName = ""
                except Exception:
                    pass
                if page is not None:
                    try:
                        page.LongName = target_name
                    except Exception:
                        pass

            for index, column_values in enumerate(source_columns):
                target_column = _worksheet_column(sheet, index)
                if patched is None:
                    try:
                        _set_column_data_format(target_column, column_values, force=True)
                    except Exception as exc:
                        return ResultEnvelope.fail(
                            "IMPORT_COLUMN_FORMAT_FAILED",
                            f"Origin rejected format for imported column {index}: {exc}",
                            data={
                                "worksheet_ref": worksheet_ref,
                                "stage": "format",
                                "failed_column": index,
                            },
                        )
                for attribute in ("Units", "Comments"):
                    if target_mode == "new_workbook":
                        try:
                            setattr(target_column, attribute, "")
                        except Exception:
                            pass
                if column_labels and index < len(column_labels) and column_labels[index]:
                    try:
                        target_column.LongName = column_labels[index]
                        labels_applied += 1
                    except Exception:
                        pass

            self._current_stage = "validate"
            (
                profiles,
                mismatched_columns,
                empty_destination_columns,
                label_mismatches,
            ) = _verify_import_columns(sheet, source_columns, column_labels)
            result_data = {
                "worksheet": target_name,
                "worksheet_ref": worksheet_ref,
                "workbook": page_name if created_name else None,
                "worksheet_name": sheet_name_actual,
                "rows": len(rectangular),
                "columns": width,
                "column_labels": column_labels,
                "column_labels_applied": labels_applied,
                "header_mode": "explicit" if has_header is not None else "auto",
                "target_mode": target_mode,
                "source_mode": "snapshot",
                "source_sha256": source_sha256,
                "label_mismatches": label_mismatches,
                "set_data_returns": set_data_returns,
                "column_profiles": profiles,
                "non_empty_count": sum(item["destination"]["non_empty_count"] for item in profiles),
                "template_reset": template_reset,
                "stage": "validate",
            }
            if empty_destination_columns:
                return ResultEnvelope.fail(
                    "IMPORT_DATA_LOSS",
                    "One or more populated source columns became empty in Origin",
                    data={
                        **result_data,
                        "failed_columns": empty_destination_columns,
                    },
                )
            if mismatched_columns or label_mismatches:
                return ResultEnvelope.fail(
                    "IMPORT_VALIDATION_FAILED",
                    "Origin readback did not match one or more imported columns",
                    data={**result_data, "failed_columns": mismatched_columns},
                )
            return _finish_import(result_data, sheet, source_columns, column_labels, target_mode)

        result = self._submit(import_rows)
        if result.success:
            return replace(result, artifacts=[Artifact(str(source), "input_data")])
        return result
