"""Worksheet range, format and column adapters."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..native.formulas import column_index as letter_index
from ..services.worksheets import table_from_com_value
from .constants import ORIGIN_ARRAY1D_STR, ORIGIN_ARRAY2D_VARIANT
from .project_support import (
    safe_attr,
)
from .worksheet_support import (
    ORIGIN_DATA_FORMAT_NUMERIC,
    ORIGIN_DATA_FORMAT_TEXT,
    ORIGIN_DATA_FORMAT_TEXT_NUMERIC,
    column_data_format,
    normalize_cell,
    worksheet_reference,
)


def _flush_auto_recalculation(app: Any) -> bool | None:
    """Run Origin's pending auto-update queue after an input mutation."""

    execute = getattr(app, "Execute", None)
    if not callable(execute):
        return None
    result = execute("run -p au;")
    return not (result is False or result == 0)


def _is_optional_com_argument_error(exc: Exception) -> bool:
    hresult = getattr(exc, "hresult", None)
    if hresult is None and exc.args and isinstance(exc.args[0], int):
        hresult = exc.args[0]
    if isinstance(hresult, int) and hresult > 0x7FFFFFFF:
        hresult -= 0x100000000
    return hresult in {-2147352572, -2147352571, -2147352562}


def _column_values(column: Any, data_format: int, start: int, end: int) -> list[Any]:
    try:
        raw = column.GetData(data_format, start, end)
    except Exception as exc:
        if not _is_optional_com_argument_error(exc):
            raise
        raw = column.GetData(data_format, start, end, 0)
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        return [raw]
    # Column.GetData can be a vector or a single-column SAFEARRAY.
    return [
        (item[0] if item else None) if isinstance(item, (list, tuple)) else item for item in raw
    ]


def _column_string_values(column: Any, r1: int, r2: int) -> list[Any]:
    return _column_values(column, ORIGIN_ARRAY1D_STR, r1, r2)


def _column_variant_values(column: Any, r1: int, r2: int) -> list[Any]:
    return [
        normalize_cell(value) for value in _column_values(column, ORIGIN_ARRAY2D_VARIANT, r1, r2)
    ]


def _set_column_data_format(column: Any, values: list[Any], *, force: bool) -> int:
    requested = column_data_format(values)
    current = safe_attr(column, "DataFormat")
    if not force and requested == ORIGIN_DATA_FORMAT_NUMERIC and current is not None:
        # Preserve existing numeric/date/mixed presentation during a partial patch.
        if current != ORIGIN_DATA_FORMAT_TEXT:
            requested = int(current)
    if current != requested:
        column.DataFormat = requested
    if requested == ORIGIN_DATA_FORMAT_TEXT_NUMERIC and safe_attr(
        column, "TextAndNumericSetAlwaysAsText"
    ):
        column.TextAndNumericSetAlwaysAsText = False
    return requested


def _worksheet_table(raw: Any, *, single_column: bool) -> list[list[Any]]:
    # A flat array from Worksheet.GetData is a row unless a single column
    # was requested. Never reinterpret a cropped multi-column table as a column.
    if (
        single_column
        and isinstance(raw, (tuple, list))
        and raw
        and not isinstance(raw[0], (list, tuple))
    ):
        return [[value] for value in raw]
    return table_from_com_value(raw)


def _readback_matrix(
    sheet: Any,
    *,
    row: int,
    column: int,
    rows: int,
    columns: int,
) -> list[list[Any]]:
    if rows == 0 or columns == 0:
        return []
    raw = sheet.GetData(
        row,
        column,
        row + rows - 1,
        column + columns - 1,
        ORIGIN_ARRAY2D_VARIANT,
    )
    table = _worksheet_table(raw, single_column=columns == 1)
    # Missing cells (None) differ from an incomplete COM response. Padding
    # here would turn a short read into a destructive "preserved" write.
    return [[normalize_cell(value) for value in item] for item in table]


def _system_worksheet_template(app: Any) -> tuple[str, bool]:
    """Prefer Origin's installation template over a user-customized Origin.otwu."""

    try:
        program_path = Path(str(app.Path(4))).expanduser().resolve()
    except Exception:
        return "Origin", False
    localization = program_path / "Localization"
    candidates = [
        localization / "E" / "ORIGIN.otwu",
        localization / "C" / "ORIGIN.otwu",
        program_path / "Templates" / "ORIGIN.otwu",
    ]
    if localization.is_dir():
        candidates.extend(sorted(localization.glob("*/ORIGIN.otwu")))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate), True
    return "Origin", False


def _checked_column_index(sheet: Any, index: int, column: str | int) -> int:
    count = safe_attr(sheet, "Cols")
    if index < 0 or (count is not None and index >= int(count)):
        raise LookupError(f"Origin worksheet column is out of range: {column}")
    return index


def _column_index(sheet: Any, column: str | int) -> int:
    if isinstance(column, bool):
        raise LookupError("Column index must be an integer or column name")
    if isinstance(column, int):
        return _checked_column_index(sheet, column, column)
    text = str(column).strip()
    if text.isdigit():
        return _checked_column_index(sheet, int(text), column)
    try:
        found = sheet.FindCol(text, 0, False)
        found_index = int(getattr(found, "Index", found)) if found is not None else -1
    except Exception:
        found_index = -1
    if found_index < 0:
        # Permit simple A/B/C references when labels are unavailable.
        if re.fullmatch(r"[A-Za-z]{1,3}", text):
            return _checked_column_index(sheet, letter_index(text), column)
        raise LookupError(f"Origin worksheet column not found: {column}")
    return _checked_column_index(sheet, found_index, column)


def _next_formula_column_index(sheet: Any, column: str | int) -> int:
    count = safe_attr(sheet, "Cols")
    if count is None:
        raise LookupError(f"Origin worksheet column is out of range: {column}")
    if isinstance(column, bool):
        raise LookupError(f"Origin worksheet column is out of range: {column}")
    if isinstance(column, int):
        index = column
    else:
        text = str(column).strip()
        if text.isdigit():
            index = int(text)
        elif re.fullmatch(r"[A-Za-z]{1,3}", text):
            index = letter_index(text)
        else:
            raise LookupError(f"Origin worksheet column not found: {column}")
    if index != int(count):
        raise LookupError(f"Origin worksheet column is out of range: {column}")
    return index


def _worksheet_column(sheet: Any, column: str | int) -> Any:
    column_index = _column_index(sheet, column)
    columns = safe_attr(sheet, "Columns") or safe_attr(sheet, "DataObjectBases")
    if columns is not None:
        # Do not compact failed Item lookups into a list. That can shift the
        # index and apply a label or format to a different column.
        getter = getattr(columns, "Item", None)
        if callable(getter):
            resolved = getter(column_index)
        elif callable(columns):
            resolved = columns(column_index)
        else:
            resolved = columns[column_index]
        if resolved is not None:
            return resolved
    raise LookupError(f"Origin worksheet column was not found: {column}")


def _resolve_worksheet(app: Any, identifier: str) -> Any:
    reference = worksheet_reference(identifier)
    sheet = app.FindWorksheet(reference)
    if sheet is None:
        raise LookupError(f"Origin worksheet not found: {identifier}")
    return sheet
