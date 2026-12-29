"""Worksheet reads, writes, formulas and transformations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..contracts import ResultEnvelope
from ..native.common import NativeValidationError
from ..native.formulas import (
    ColumnFormulaPlan,
    build_column_formula_plan,
    column_letters,
    execute_column_formula_plan,
)
from ..objects.worksheets import (
    TransformValidationError,
    build_calculated_column_formula,
    transform_table,
)
from .constants import ORIGIN_ARRAY2D_VARIANT, WORKSHEET_DATA_FORMATS
from .project_support import (
    collection_items,
    safe_attr,
    same_origin_object,
)
from .runtime import OriginRuntime, _owned_operation, _serialized_operation
from .worksheet_io import (
    _column_index,
    _column_string_values,
    _column_variant_values,
    _flush_auto_recalculation,
    _next_formula_column_index,
    _readback_matrix,
    _resolve_worksheet,
    _set_column_data_format,
    _worksheet_column,
    _worksheet_table,
)
from .worksheet_support import (
    is_missing_cell,
    matrix_mismatches,
    normalize_cell,
    worksheet_reference,
)


def _apply_formula(app: Any, column: Any, plan: ColumnFormulaPlan) -> dict[str, Any]:
    data = execute_column_formula_plan(app, column, plan)
    values = _column_variant_values(column, plan.row_start, plan.row_end)
    sample = values if len(values) <= 25 else [values[0], values[len(values) // 2], values[-1]]
    return {
        **data,
        "value_readback_verified": True,
        "value_readback": sample,
        "value_count": len(values),
        "non_empty_count": sum(value is not None for value in values),
    }


def _format_columns(
    sheet: Any, values: list[list[Any]], start: int, width: int, *, partial: int = 0
) -> list[int]:
    return [
        _set_column_data_format(
            _worksheet_column(sheet, start + offset),
            [item[offset] for item in values],
            force=offset >= partial,
        )
        for offset in range(width)
    ]


class WorksheetOperations(OriginRuntime):
    @_owned_operation
    def append_analysis_column(
        self, name: str, label: str, rows: list[int], values: list[float]
    ) -> ResultEnvelope:
        """Append a new, editable column without closing gaps in the source rows."""
        if not rows or len(rows) != len(values) or min(rows) < 0:
            return ResultEnvelope.fail("ANALYSIS_OUTPUT_INVALID", "No aligned result rows")

        def prepare() -> ResultEnvelope:
            sheet = _resolve_worksheet(self._require_app(), name)
            for i in range(int(sheet.Cols)):
                col = _worksheet_column(sheet, i)
                if any(
                    str(safe_attr(col, attr, "")).strip().casefold() == label.casefold()
                    for attr in ("Name", "LongName")
                ):
                    return ResultEnvelope.fail("OUTPUT_EXISTS", f"Column already exists: {label}")
            return ResultEnvelope.ok({"index": int(sheet.Cols)})

        checked = self._submit(prepare)
        if not checked.success:
            return checked
        index = checked.data["index"]
        block: list[list[Any]] = [[None] for _ in range(max(rows) + 1)]
        for row, value in zip(rows, values, strict=True):
            block[row][0] = value
        written = self.write_worksheet(name, block, column=index)
        if not written.success:
            return written

        def finish() -> ResultEnvelope:
            sheet = _resolve_worksheet(self._require_app(), name)
            col = _worksheet_column(sheet, index)
            col.LongName = label
            if col.LongName != label:
                return ResultEnvelope.fail("COLUMN_LABEL_UNCONFIRMED", label)
            sheet.Execute(f"wks.col{index + 1}.width={min(42, max(18, len(label) + 3))};")
            return ResultEnvelope.ok(
                {
                    "index": index,
                    "label": label,
                    "count": len(values),
                    "worksheet": name,
                    "editable": True,
                }
            )

        return self._submit(finish)

    @_owned_operation
    def set_column_formula(
        self,
        *,
        worksheet_ref: str,
        column: str | int,
        formula: str,
        before_script: str = "",
        row_start: int = 0,
        row_end: int = -1,
        recalculate_mode: str = "auto",
    ) -> ResultEnvelope:
        def execute() -> ResultEnvelope:
            app = self._require_app()
            sheet = _resolve_worksheet(app, worksheet_ref)
            try:
                append_column = False
                try:
                    resolved_index = _column_index(sheet, column)
                except LookupError:
                    resolved_index = _next_formula_column_index(sheet, column)
                    append_column = True
                plan = build_column_formula_plan(
                    worksheet_ref=worksheet_reference(worksheet_ref),
                    column=resolved_index,
                    formula=formula,
                    before_script=before_script,
                    row_start=row_start,
                    row_end=row_end,
                    recalculate_mode=recalculate_mode,
                )
                if append_column:
                    sheet.Cols = resolved_index + 1
                resolved_column = _worksheet_column(sheet, resolved_index)
                data = _apply_formula(app, resolved_column, plan)
            except (LookupError, NativeValidationError) as exc:
                code = getattr(exc, "code", "COLUMN_FORMULA_INVALID")
                return ResultEnvelope.fail(code, str(exc))
            except Exception as exc:
                return ResultEnvelope.fail(
                    "COLUMN_FORMULA_UNCONFIRMED",
                    f"Origin formula value readback failed: {exc}",
                )
            return ResultEnvelope.ok(data)

        return self._submit(execute, stage="set_column_formula")

    @_owned_operation
    def transform_worksheet(
        self,
        *,
        source_ref: str,
        destination_ref: str,
        action: str,
        options: Mapping[str, Any] | None = None,
    ) -> ResultEnvelope:
        normalized_action = action.strip().lower()
        transform_options = dict(options or {})
        execution_mode = (
            str(transform_options.pop("execution_mode", "origin_native")).strip().lower()
        )
        before_script = str(transform_options.pop("before_script", ""))
        row_start = transform_options.pop("row_start", 0)
        row_end = transform_options.pop("row_end", -1)
        recalculate_mode = str(transform_options.pop("recalculate_mode", "auto")).strip().lower()

        if execution_mode not in {"origin_native", "materialized"}:
            return ResultEnvelope.fail(
                "WORKSHEET_TRANSFORM_INVALID",
                f"unsupported worksheet execution_mode: {execution_mode}",
            )

        if normalized_action == "calculated_column" and execution_mode == "origin_native":
            if worksheet_reference(source_ref) != worksheet_reference(destination_ref):
                return ResultEnvelope.fail(
                    "NATIVE_CALCULATED_COLUMN_REQUIRES_SAME_WORKSHEET",
                    "Origin-native calculated columns must be added to their source worksheet",
                )

            def execute_native_formula() -> ResultEnvelope:
                app = self._require_app()
                sheet = _resolve_worksheet(app, source_ref)
                name = str(transform_options.get("name", "")).strip()
                if not name:
                    return ResultEnvelope.fail(
                        "WORKSHEET_TRANSFORM_INVALID",
                        "calculated column name must be non-empty",
                    )
                unknown = sorted(set(transform_options) - {"name", "left", "operator", "right"})
                if unknown:
                    return ResultEnvelope.fail(
                        "WORKSHEET_TRANSFORM_INVALID",
                        f"unknown options for calculated_column: {', '.join(unknown)}",
                    )
                existing_columns = collection_items(safe_attr(sheet, "Columns"))
                existing_names = {
                    str(safe_attr(item, field, "")).strip().casefold()
                    for item in existing_columns
                    for field in ("Name", "LongName")
                    if str(safe_attr(item, field, "")).strip()
                }
                if name.casefold() in existing_names:
                    return ResultEnvelope.fail(
                        "CALCULATED_COLUMN_EXISTS",
                        "The calculated column already exists; use origin_set_column_formula to update it",
                    )
                try:
                    left_index = _column_index(sheet, str(transform_options.get("left", "")))
                    right_index = _column_index(sheet, str(transform_options.get("right", "")))
                    formula = build_calculated_column_formula(
                        left_column=column_letters(left_index),
                        operator_name=str(transform_options.get("operator", "")),
                        right_column=column_letters(right_index),
                    )
                    target_index = int(safe_attr(sheet, "Cols", len(existing_columns)))
                    plan = build_column_formula_plan(
                        worksheet_ref=worksheet_reference(source_ref),
                        column=target_index,
                        formula=formula,
                        before_script=before_script,
                        row_start=row_start,
                        row_end=row_end,
                        recalculate_mode=recalculate_mode,
                    )
                    sheet.Cols = target_index + 1
                    target_column = _worksheet_column(sheet, target_index)
                    target_column.LongName = name
                    if str(safe_attr(target_column, "LongName", "")) != name:
                        return ResultEnvelope.fail(
                            "CALCULATED_COLUMN_LABEL_UNCONFIRMED",
                            "Origin did not preserve the calculated column label",
                        )
                    data = _apply_formula(app, target_column, plan)
                except (
                    LookupError,
                    NativeValidationError,
                    TransformValidationError,
                ) as exc:
                    return ResultEnvelope.fail(
                        getattr(exc, "code", "WORKSHEET_TRANSFORM_INVALID"),
                        str(exc),
                    )
                data.update(
                    {
                        "action": normalized_action,
                        "execution_mode": "origin_native",
                        "source_ref": source_ref,
                        "destination_ref": destination_ref,
                        "column_label": name,
                    }
                )
                return ResultEnvelope.ok(data)

            return self._submit(
                execute_native_formula,
                stage="transform_worksheet_calculated_column_native",
            )

        def read_source() -> ResultEnvelope:
            app = self._require_app()
            source = _resolve_worksheet(app, source_ref)
            destination = _resolve_worksheet(app, destination_ref)
            if worksheet_reference(source_ref).casefold() == worksheet_reference(
                destination_ref
            ).casefold() or same_origin_object(source, destination):
                return ResultEnvelope.fail(
                    "IN_PLACE_TRANSFORM_BLOCKED",
                    "Worksheet transforms require a distinct destination_ref",
                )
            columns = [
                str(safe_attr(item, "LongName", "") or safe_attr(item, "Name", ""))
                for item in collection_items(source.Columns)
            ]
            rows = _worksheet_table(
                source.GetData(0, 0, -1, -1, ORIGIN_ARRAY2D_VARIANT),
                single_column=len(columns) == 1,
            )
            return ResultEnvelope.ok({"rows": rows, "columns": columns})

        # Pandas must never consume the COM worker's timeout or hold COM objects.
        snapshot = self._submit(read_source, stage="transform_worksheet_read", retryable=True)
        if not snapshot.success:
            return snapshot
        try:
            transformed = transform_table(
                [[normalize_cell(value) for value in row] for row in snapshot.data["rows"]],
                snapshot.data["columns"],
                action=normalized_action,
                options=transform_options,
            )
        except TransformValidationError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def write_result() -> ResultEnvelope:
            destination = _resolve_worksheet(self._require_app(), destination_ref)
            width = len(transformed.columns)
            destination.Cols = width
            column_data_formats = _format_columns(destination, transformed.rows, 0, width)
            if transformed.rows and destination.SetData(transformed.rows, 0, 0) == 0:
                return ResultEnvelope.fail(
                    "WORKSHEET_TRANSFORM_WRITE_REJECTED",
                    "Origin rejected the transformed worksheet block",
                )
            destination.Rows = transformed.output_rows
            destination_columns = [_worksheet_column(destination, index) for index in range(width)]
            for column, label in zip(destination_columns, transformed.columns, strict=True):
                column.LongName = label
            readback = _readback_matrix(
                destination,
                row=0,
                column=0,
                rows=transformed.output_rows,
                columns=width,
            )
            mismatches = matrix_mismatches(transformed.rows, readback)
            actual_rows = int(destination.Rows)
            actual_columns = int(destination.Cols)
            actual_formats = [int(column.DataFormat) for column in destination_columns]
            label_mismatches = [
                {"column": index, "expected": label, "actual": actual}
                for index, label in enumerate(transformed.columns)
                if (actual := str(destination_columns[index].LongName)) != label
            ]
            dimension_verified = actual_rows == transformed.output_rows and actual_columns == width
            formats_verified = actual_formats == column_data_formats
            verified = (
                not mismatches and dimension_verified and formats_verified and not label_mismatches
            )
            data = {
                "action": transformed.action,
                "execution_mode": "materialized",
                "source_ref": source_ref,
                "destination_ref": destination_ref,
                "input_rows": transformed.input_rows,
                "output_rows": transformed.output_rows,
                "columns": transformed.columns,
                "column_data_formats": column_data_formats,
                "actual_column_data_formats": actual_formats,
                "formats_verified": formats_verified,
                "dimension_verified": dimension_verified,
                "actual_dimensions": [actual_rows, actual_columns],
                "label_mismatches": label_mismatches,
                "readback_verified": verified,
                "mismatches": mismatches,
            }
            if not verified:
                return ResultEnvelope.fail(
                    "WORKSHEET_TRANSFORM_UNCONFIRMED",
                    "Origin readback, formats, dimensions, or labels did not match the transformed worksheet",
                    data=data,
                )
            return ResultEnvelope.ok(data)

        return self._submit(write_result, stage=f"transform_worksheet_{action}")

    @_owned_operation
    def write_worksheet(
        self,
        name: str,
        values: list[list[Any]],
        *,
        row: int = 0,
        column: int = 0,
    ) -> ResultEnvelope:
        width = len(values[0]) if values else 0
        if not width or any(len(item) != width for item in values):
            return ResultEnvelope.fail(
                "INVALID_WORKSHEET_VALUES",
                "Write a non-empty rectangle, using null for blank cells",
            )
        if row < 0 or column < 0:
            return ResultEnvelope.fail(
                "INVALID_WORKSHEET_RANGE",
                "row and column offsets must be non-negative",
            )

        def write() -> ResultEnvelope:
            app = self._require_app()
            sheet = _resolve_worksheet(app, name)
            initial_rows, initial_columns = int(sheet.Rows), int(sheet.Cols)
            existing_width = min(width, max(0, initial_columns - column))
            end = row + len(values)
            preservation_rows = max(initial_rows, end)
            preserved_rows = min(row, initial_rows) + max(0, initial_rows - end)
            preserved_cell_count = preserved_rows * existing_width

            # Read only existing columns, and only when there is data outside
            # the requested rectangle. A partial SetData truncates tails in 9.8.
            if preserved_cell_count:
                merged = _readback_matrix(
                    sheet,
                    row=0,
                    column=column,
                    rows=initial_rows,
                    columns=existing_width,
                )
                # Reopened books can have 20 visible rows but only 6 populated.
                # Confirm the extent independently before shortening the snapshot.
                if 0 < len(merged) < initial_rows:
                    columns = [_worksheet_column(sheet, column + i) for i in range(existing_width)]
                    if all(callable(safe_attr(c, "GetData")) for c in columns):
                        full = [_column_variant_values(c, 0, -1) for c in columns]
                        if max(map(len, full)) == len(merged):
                            check = [
                                [v[r] if r < len(v) else None for v in full]
                                for r in range(len(merged))
                            ]
                            if not matrix_mismatches(check, merged):
                                initial_rows = len(merged)
                                preservation_rows = max(initial_rows, end)
                                preserved_rows = min(row, initial_rows) + max(0, initial_rows - end)
                                preserved_cell_count = preserved_rows * existing_width
                if len(merged) != initial_rows or any(
                    len(item) != existing_width for item in merged
                ):
                    return ResultEnvelope.fail(
                        "WORKSHEET_SNAPSHOT_INCOMPLETE",
                        "Origin returned an incomplete column snapshot. No cells were written.",
                        data={
                            "expected_shape": [initial_rows, existing_width],
                            "stage": "snapshot",
                        },
                    )
                if existing_width < width:
                    for item in merged:
                        item.extend([None] * (width - existing_width))
            else:
                merged = []
            if len(merged) < row:
                merged.extend([None] * width for _ in range(row - len(merged)))
            merged[row:end] = values
            if initial_columns < column + width:
                sheet.Cols = column + width
            formats = _format_columns(
                sheet,
                merged,
                column,
                width,
                partial=existing_width if preserved_rows else 0,
            )
            set_result = sheet.SetData(merged, 0, column)
            base_data = {
                "worksheet": name,
                "worksheet_ref": name,
                "rows": len(values),
                "columns": width,
                "range": [
                    row,
                    column,
                    end - 1,
                    column + width - 1,
                ],
                "set_data_return": set_result,
                "column_data_formats": formats,
                "preservation_range": [
                    0,
                    column,
                    preservation_rows - 1,
                    column + width - 1,
                ],
                "stage": "write",
            }
            if set_result == 0:
                return ResultEnvelope.fail(
                    "WORKSHEET_WRITE_REJECTED",
                    "Origin explicitly rejected Worksheet.SetData",
                    data=base_data,
                )
            auto_recalculation_flushed = _flush_auto_recalculation(app)
            if auto_recalculation_flushed is False:
                return ResultEnvelope.fail(
                    "AUTO_RECALCULATION_UNCONFIRMED",
                    "Origin accepted the worksheet write but rejected pending auto recalculation",
                    data={**base_data, "stage": "recalculate"},
                )
            readback = _readback_matrix(
                sheet,
                row=0,
                column=column,
                rows=preservation_rows,
                columns=width,
            )
            mismatches = matrix_mismatches(merged, readback)
            requested_readback = readback[row:end]
            requested_mismatches = (
                matrix_mismatches(values, requested_readback) if mismatches else []
            )
            actual_formats = [
                int(_worksheet_column(sheet, column + offset).DataFormat) for offset in range(width)
            ]
            verified_data = {
                **base_data,
                "stage": "verify",
                "readback_verified": not requested_mismatches,
                "surrounding_readback_verified": not mismatches,
                "preserved_cell_count": preserved_cell_count,
                "formats_verified": actual_formats == formats,
                "actual_column_data_formats": actual_formats,
                "non_empty_count": sum(
                    not is_missing_cell(value) for item in requested_readback for value in item
                ),
                "mismatches": mismatches,
                "requested_mismatches": requested_mismatches,
                "auto_recalculation_flushed": auto_recalculation_flushed,
            }
            if mismatches or actual_formats != formats:
                return ResultEnvelope.fail(
                    "WORKSHEET_WRITE_UNCONFIRMED",
                    "Origin readback did not match the requested worksheet write",
                    data=verified_data,
                )
            return ResultEnvelope.ok(verified_data)

        return self._submit(write)

    @_serialized_operation
    def read_worksheet(
        self,
        name: str,
        *,
        r1: int = 0,
        c1: int = 0,
        r2: int = -1,
        c2: int = -1,
        data_format: str = "auto",
    ) -> ResultEnvelope:
        if r1 < 0 or c1 < 0 or (r2 != -1 and r2 < r1) or (c2 != -1 and c2 < c1):
            return ResultEnvelope.fail(
                "INVALID_WORKSHEET_RANGE",
                "Use zero-based, inclusive worksheet bounds or -1 for the end",
            )
        normalized_format = str(data_format).lower()
        if normalized_format not in {*WORKSHEET_DATA_FORMATS, "categorical_label"}:
            return ResultEnvelope.fail(
                "INVALID_DATA_FORMAT",
                "data_format must be auto, numeric, string, variant, or categorical_label",
            )

        def read() -> dict[str, Any]:
            app = self._require_app()
            sheet = _resolve_worksheet(app, name)
            if normalized_format == "categorical_label":
                end_column = int(safe_attr(sheet, "Cols", 0)) - 1 if c2 == -1 else c2
                end_row = int(safe_attr(sheet, "Rows", 0)) - 1 if r2 == -1 else r2
                columns = safe_attr(sheet, "Columns")
                column_values = [
                    _column_string_values(columns.Item(index), r1, end_row)
                    for index in range(c1, end_column + 1)
                ]
                row_count = max((len(values) for values in column_values), default=0)
                table = [
                    [values[row] if row < len(values) else None for values in column_values]
                    for row in range(row_count)
                ]
            else:
                values = sheet.GetData(
                    r1,
                    c1,
                    r2,
                    c2,
                    WORKSHEET_DATA_FORMATS[normalized_format],
                )
                end_column = int(sheet.Cols) - 1 if c2 == -1 else c2
                table = _worksheet_table(values, single_column=end_column == c1)
                if normalized_format != "string":
                    table = [[normalize_cell(value) for value in item] for item in table]
            return {
                "worksheet": name,
                "range": [r1, c1, r2, c2],
                "data_format": normalized_format,
                "values": table,
            }

        return self._submit(read, retryable=True)
