"""Native and Python analysis operations and LabTalk."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from ..contracts import Artifact, ResultEnvelope
from ..native.common import NativeValidationError, OutputRef, RangeRef
from ..native.formulas import (
    column_letters,
)
from ..native.operations import (
    build_analysis_template_plan,
    execute_analysis_template_plan,
    execute_xfunction_plan,
    read_analysis_operation,
    recalculate_operation,
)
from ..native.xfunctions import build_xfunction_plan, verified_native_analysis_methods
from ..services.analysis import build_analysis_request, run_analysis_data
from ..services.worksheets import table_from_com_value
from .constants import ORIGIN_ARRAY2D_NUMERIC
from .project_support import (
    safe_call as _safe_call,
)
from .runtime import OriginRuntime, _owned_operation, _serialized_operation
from .worksheet_io import _column_index, _resolve_worksheet
from .worksheet_support import is_missing_cell, worksheet_reference

FILTER_OPERATORS: dict[str, Callable[[float, float], bool]] = {
    "gt": lambda value, threshold: value > threshold,
    "ge": lambda value, threshold: value >= threshold,
    "lt": lambda value, threshold: value < threshold,
    "le": lambda value, threshold: value <= threshold,
    "eq": lambda value, threshold: value == threshold,
    "ne": lambda value, threshold: value != threshold,
}


def _normalize_analysis_filters(
    filters: list[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for condition in filters or []:
        unknown = sorted(set(condition) - {"column", "operator", "value"})
        if unknown:
            raise ValueError(f"Unsupported filter fields: {', '.join(unknown)}")
        column = str(condition.get("column", "")).lower()
        operator = str(condition.get("operator", "")).lower()
        if column not in {"x", "y"}:
            raise ValueError("Filter column must be x or y")
        if operator not in FILTER_OPERATORS:
            raise ValueError("Filter operator must be gt, ge, lt, le, eq, or ne")
        normalized.append(
            {"column": column, "operator": operator, "value": float(condition["value"])}
        )
    return normalized


class AnalysisOperations(OriginRuntime):
    @_owned_operation
    def run_xfunction(
        self,
        *,
        name: str,
        parameters: Mapping[str, Any],
        outputs: Mapping[str, Any] | None = None,
        create_operation: bool = False,
        recalculate_mode: str = "none",
        allow_unverified: bool = False,
    ) -> ResultEnvelope:
        try:
            plan = build_xfunction_plan(
                name,
                parameters,
                outputs=outputs,
                create_operation=create_operation,
                recalculate_mode=recalculate_mode,
                allow_unverified=allow_unverified,
            )
        except NativeValidationError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def execute() -> ResultEnvelope:
            try:
                return ResultEnvelope.ok(
                    execute_xfunction_plan(self._require_app(), plan, self._analysis_operations)
                )
            except NativeValidationError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))

        return self._submit(execute, stage="run_xfunction")

    @_serialized_operation
    def list_analysis_operations(self, *, scope_ref: str | None = None) -> ResultEnvelope:
        def collect() -> ResultEnvelope:
            self._require_app()
            try:
                operations = self._analysis_operations.list(scope_ref)
            except NativeValidationError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))
            return ResultEnvelope.ok(
                {
                    "operations": operations,
                    "count": len(operations),
                    "scope_ref": scope_ref,
                    "managed_only": True,
                }
            )

        return self._submit(collect, retryable=True, stage="list_analysis_operations")

    @_serialized_operation
    def get_analysis_operation(self, *, operation_ref: str) -> ResultEnvelope:
        def read() -> ResultEnvelope:
            try:
                return ResultEnvelope.ok(
                    read_analysis_operation(
                        self._require_app(), operation_ref, self._analysis_operations
                    )
                )
            except NativeValidationError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))

        return self._submit(read, retryable=True, stage="get_analysis_operation")

    @_owned_operation
    def recalculate_analysis(self, *, operation_ref: str, wait: bool = True) -> ResultEnvelope:
        def recalculate() -> ResultEnvelope:
            try:
                return ResultEnvelope.ok(
                    recalculate_operation(
                        self._require_app(),
                        operation_ref,
                        self._analysis_operations,
                        wait=wait,
                    )
                )
            except NativeValidationError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))

        return self._submit(recalculate, stage="recalculate_analysis")

    @_owned_operation
    def manage_analysis_template(
        self,
        *,
        action: str,
        path: str,
        workbook_ref: str | None = None,
        overwrite: bool = False,
    ) -> ResultEnvelope:
        try:
            plan = build_analysis_template_plan(
                action=action,
                path=path,
                workbook_ref=workbook_ref,
                overwrite=overwrite,
            )
        except NativeValidationError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def execute() -> ResultEnvelope:
            try:
                data = execute_analysis_template_plan(self._require_app(), plan)
            except NativeValidationError as exc:
                return ResultEnvelope.fail(exc.code, str(exc))
            artifacts = (
                [Artifact(str(plan.path), "analysis_template")] if plan.action == "save" else []
            )
            return ResultEnvelope.ok(data, artifacts=artifacts)

        return self._submit(execute, stage=f"analysis_template_{plan.action}")

    @_owned_operation
    def execute_labtalk(
        self,
        *,
        script: str,
        segments: list[str] | None = None,
        result_variable: str | None = None,
        result_variables: list[str] | None = None,
        result_numeric_variables: list[str] | None = None,
        result_string_variables: list[str] | None = None,
        warning_variable: str | None = None,
    ) -> ResultEnvelope:
        if segments is not None and script.strip():
            return ResultEnvelope.fail(
                "AMBIGUOUS_LABTALK_INPUT",
                "Provide either script or explicit segments, not both",
            )
        commands = list(segments) if segments is not None else [script]
        if not commands or any(not command.strip() for command in commands):
            return ResultEnvelope.fail(
                "EMPTY_LABTALK",
                "LabTalk script or every explicit segment must be non-empty",
            )
        numeric_names: list[str] = []
        for name in [result_variable, *(result_variables or []), *(result_numeric_variables or [])]:
            if name and name not in numeric_names:
                numeric_names.append(name)
        string_names: list[str] = []
        for name in result_string_variables or []:
            if name and name not in string_names:
                string_names.append(name)
        overlap = sorted(set(numeric_names) & set(string_names))
        if overlap:
            return ResultEnvelope.fail(
                "AMBIGUOUS_LABTALK_RESULT",
                f"Variables cannot be declared as both numeric and string: {', '.join(overlap)}",
            )

        def execute() -> ResultEnvelope:
            app = self._require_app()
            for segment_index, command in enumerate(commands, start=1):
                self._current_stage = "execute_segment"
                executed = app.Execute(command)
                if executed in (False, 0):
                    return ResultEnvelope.fail(
                        "LABTALK_EXECUTION_FAILED",
                        f"Origin rejected LabTalk segment {segment_index}",
                        data={
                            "stage": "execute_segment",
                            "failed_segment": segment_index,
                            "failed_statement": command,
                            "completed_segments": segment_index - 1,
                            "total_segments": len(commands),
                            "origin_error_numeric": _safe_call(app, "LTVar", "@LSE", default=None),
                            "origin_error_string": _safe_call(app, "LTStr", "%Z", default=None),
                        },
                    )

            self._current_stage = "collect_results"
            numeric_output = {name: app.LTVar(name) for name in numeric_names}
            string_output = {name: app.LTStr(name) for name in string_names}
            output = {**numeric_output, **string_output}
            warnings: list[str] = []
            if result_variable or result_variables:
                warnings.append(
                    "result_variable/result_variables are deprecated numeric-only aliases; "
                    "use result_numeric_variables or result_string_variables"
                )
            if warning_variable:
                warning_value = app.LTStr(warning_variable)
                warnings.extend(
                    line.strip() for line in str(warning_value).splitlines() if line.strip()
                )
            return ResultEnvelope.ok(
                {
                    "executed": True,
                    "segmented": segments is not None,
                    "completed_segments": len(commands),
                    "total_segments": len(commands),
                    "result_variable": result_variable,
                    "result": output.get(result_variable) if result_variable else None,
                    "output": output,
                    "numeric_output": numeric_output,
                    "string_output": string_output,
                    "warning_variable": warning_variable,
                },
                warnings=warnings,
            )

        return self._submit(execute, stage="execute_segment")

    @_serialized_operation
    def run_analysis(
        self,
        *,
        worksheet_name: str,
        method: str,
        x_column: str | int,
        y_column: str | int,
        options: dict[str, Any] | None = None,
        row_start: int = 0,
        row_end: int = -1,
        filters: list[Mapping[str, Any]] | None = None,
        row_order: str = "as_is",
    ) -> ResultEnvelope:
        try:
            request = build_analysis_request(
                method=method,
                x_column=str(x_column),
                y_column=str(y_column),
                options=options,
            )
        except ValueError as exc:
            return ResultEnvelope.fail("INVALID_ANALYSIS_REQUEST", str(exc))
        if row_start < 0 or (row_end != -1 and row_end < row_start):
            return ResultEnvelope.fail(
                "INVALID_ANALYSIS_SELECTION",
                "row_start must be non-negative and row_end must be -1 or at least row_start",
            )
        if row_order not in {"as_is", "reverse"}:
            return ResultEnvelope.fail(
                "INVALID_ANALYSIS_SELECTION",
                "row_order must be as_is or reverse",
            )
        try:
            normalized_filters = _normalize_analysis_filters(filters)
        except (KeyError, TypeError, ValueError) as exc:
            return ResultEnvelope.fail("INVALID_ANALYSIS_SELECTION", str(exc))

        backend = str(request.options.get("backend", "origin_native"))
        if backend not in {"origin_native", "python"}:
            return ResultEnvelope.fail(
                "INVALID_ANALYSIS_BACKEND",
                "analysis backend must be origin_native or python",
            )
        if backend == "origin_native":
            guard = self._guard_mutation()
            if guard:
                return guard
            if row_start != 0 or row_end != -1 or normalized_filters or row_order != "as_is":
                return ResultEnvelope.fail(
                    "NATIVE_ANALYSIS_SELECTION_UNSUPPORTED",
                    "Origin-native analysis currently requires the full explicit columns with no filters or row reordering",
                )
            native_options = {
                key: value
                for key, value in request.options.items()
                if key not in {"backend", "create_operation", "recalculate_mode"}
            }
            create_operation = bool(request.options.get("create_operation", True))
            recalculate_mode = str(
                request.options.get("recalculate_mode", "auto" if create_operation else "none")
            )
            if not create_operation and recalculate_mode != "none":
                return ResultEnvelope.fail(
                    "NATIVE_ANALYSIS_OPTION_UNSUPPORTED",
                    "recalculate_mode must be none when create_operation is false",
                )
            if not (
                (method == "linear_fit" and not native_options)
                or (method == "fft" and set(native_options) <= {"sample_spacing"})
            ):
                return ResultEnvelope.fail(
                    "ORIGIN_NATIVE_METHOD_UNAVAILABLE",
                    f"No verified Origin-native mapping is available for {method} with these options",
                    data={
                        "requested_method": method,
                        "verified_methods": verified_native_analysis_methods(),
                        "backend": "origin_native",
                        "python_fallback_attempted": False,
                    },
                )
            if method == "fft" and native_options.get("sample_spacing", 1.0) != 1.0:
                return ResultEnvelope.fail(
                    "NATIVE_ANALYSIS_OPTION_UNSUPPORTED",
                    "Origin-native FFT sample_spacing mapping is not yet verified",
                )

            def execute_native() -> ResultEnvelope:
                try:
                    ref = RangeRef(worksheet_reference(worksheet_name)).value
                    sheet = _resolve_worksheet(self._require_app(), ref)
                    x = column_letters(_column_index(sheet, x_column))
                    y = column_letters(_column_index(sheet, y_column))
                    if method == "linear_fit":
                        plan = build_xfunction_plan(
                            "fitlr",
                            {"iy": RangeRef(f"{ref}!({x},{y})")},
                            outputs={"oy": OutputRef("<new>")},
                            create_operation=create_operation,
                            recalculate_mode=recalculate_mode,
                        )
                    else:
                        plan = build_xfunction_plan(
                            "fft1",
                            {"ix": RangeRef(f"{ref}!{x}"), "iy": RangeRef(f"{ref}!{y}")},
                            create_operation=create_operation,
                            recalculate_mode=recalculate_mode,
                        )
                    data = execute_xfunction_plan(
                        self._require_app(), plan, self._analysis_operations
                    )
                except LookupError as exc:
                    return ResultEnvelope.fail("ANALYSIS_COLUMN_NOT_FOUND", str(exc))
                except NativeValidationError as exc:
                    return ResultEnvelope.fail(exc.code, str(exc))
                return ResultEnvelope.ok(
                    {
                        **data,
                        "backend": "origin_native",
                        "editable_in_origin": bool(data.get("operation_created")),
                        "native_operation_created": bool(data.get("operation_created")),
                        "python_fallback_attempted": False,
                    }
                )

            return self._submit(execute_native, stage=f"native_analysis_{method}")

        def collect_analysis_data() -> ResultEnvelope:
            try:
                sheet = _resolve_worksheet(self._require_app(), worksheet_name)
                x_index = _column_index(sheet, x_column)
                y_index = _column_index(sheet, y_column)
            except LookupError as exc:
                return ResultEnvelope.fail("ANALYSIS_COLUMN_NOT_FOUND", str(exc))
            rows = table_from_com_value(
                sheet.GetData(row_start, 0, row_end, -1, ORIGIN_ARRAY2D_NUMERIC)
            )
            return ResultEnvelope.ok({"rows": rows, "indices": (x_index, y_index)})

        collected = self._submit(
            collect_analysis_data, retryable=True, stage="python_analysis_read"
        )
        if not collected.success:
            return collected
        context = dict(collected.data)
        rows = context.pop("rows")
        x_index, y_index = context.pop("indices")
        context.update(
            stage="python_analysis_compute",
            backend="python",
            worksheet=worksheet_name,
            method=method,
            x_column=x_column,
            y_column=y_column,
        )
        started = time.perf_counter()
        try:
            x_values, y_values = [], []
            for row in reversed(rows) if row_order == "reverse" else rows:
                if max(x_index, y_index) >= len(row):
                    continue
                x, y = row[x_index], row[y_index]
                if is_missing_cell(x) or is_missing_cell(y):
                    continue
                values = {"x": float(x), "y": float(y)}
                if all(
                    FILTER_OPERATORS[condition["operator"]](
                        values[condition["column"]], condition["value"]
                    )
                    for condition in normalized_filters
                ):
                    x_values.append(values["x"])
                    y_values.append(values["y"])
            context["selection"] = {
                "row_start": row_start,
                "row_end": row_end,
                "row_order": row_order,
                "filters": normalized_filters,
                "rows_read": len(rows),
                "rows_after_filter": len(x_values),
            }
            analysis = run_analysis_data(method, x_values, y_values, request.options)
        except Exception as exc:
            # Scientific backends can raise e.g. RuntimeError on failed convergence.
            return ResultEnvelope.fail(
                "ANALYSIS_EXECUTION_FAILED", str(exc), data=context, warnings=collected.warnings
            )
        return ResultEnvelope.ok(
            {
                **context,
                "result": analysis,
                "editable_in_origin": False,
                "native_operation_created": False,
                "python_fallback_attempted": False,
                "analysis_duration_ms": int((time.perf_counter() - started) * 1000),
            },
            warnings=[
                *collected.warnings,
                "Python analysis does not create a recalculating Origin Analysis Operation",
            ],
        )
