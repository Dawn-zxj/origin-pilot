"""Read-only profiling for tabular files before Origin is activated."""

from __future__ import annotations

import codecs
import csv
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, TextIO

from .utils.hashing import sha256_file


class DataInspectionError(ValueError):
    """The source file cannot be inspected under the requested contract."""


_INTEGER = re.compile(r"^[+-]?\d+$")
_FLOAT = re.compile(r"^[+-]?(?:\d+\.\d*|\d*\.\d+|\d+)(?:[eE][+-]?\d+)?$")


def _coerce_text(value: str) -> Any:
    stripped = value.strip()
    if stripped == "":
        return None
    if re.fullmatch(r"[+-]?0[0-9]+", stripped):
        return value  # preserve sample identifiers such as 0012
    if _INTEGER.fullmatch(stripped):
        try:
            return int(stripped)
        except ValueError:
            return value
    if _FLOAT.fullmatch(stripped):
        try:
            number = float(stripped)
            return number if math.isfinite(number) else value
        except ValueError:
            return value
    return value


def _normalize_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and not value:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _txt_delimiter(handle: TextIO) -> str:
    """Use explicit separators first. Avoid splitting a lone header like Voltage (V)."""
    sample = []
    for line in handle:
        if line.strip():
            sample.append(line)
        if len(sample) == 16:
            break
    handle.seek(0)
    for sep in ("\t", ","):
        if any(len(row) > 1 for row in csv.reader(sample, delimiter=sep)):
            return sep
    if any(
        len(row) > 1
        for row in csv.reader(
            (line.strip() for line in sample[1:] or sample), delimiter=" ", skipinitialspace=True
        )
    ):
        return " "
    return ","


def _read_delimited(path: Path) -> tuple[list[str], list[list[Any]]]:
    def parse(encoding: str) -> list[list[Any]]:
        with path.open("r", encoding=encoding, newline="") as handle:
            delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
            if path.suffix.lower() == ".txt":
                delimiter = _txt_delimiter(handle)
            lines = (line.strip() for line in handle) if delimiter == " " else handle
            reader = csv.reader(lines, delimiter=delimiter, skipinitialspace=delimiter == " ")
            rows = [[_coerce_text(value) for value in row] for row in reader]
            # Instrument exports often leave units outside of quotes. Rejoin
            # them only when this restores the width of the data rows.
            if delimiter == " " and _has_header(rows) and len(rows[0]) > len(rows[1]):
                labels: list[str] = []
                for token in rows[0]:
                    if labels and token and re.fullmatch(r"\(.+\)|\[.+\]", token):
                        labels[-1] += " " + token
                    else:
                        labels.append(token or "")
                if len(labels) == len(rows[1]):
                    rows[0] = labels
            return rows

    with path.open("rb") as source:
        prefix = source.read(4)
    if prefix.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return ["Data"], parse("utf-32")
    if prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return ["Data"], parse("utf-16")
    try:
        return ["Data"], parse("utf-8-sig")
    except UnicodeDecodeError:
        return ["Data"], parse("gb18030")


def _check_formula_cache(path: Path, sheet: str, blanks: set[tuple[int, int]]) -> None:
    """Distinguish missing formula caches from ordinary blank cells."""
    import openpyxl

    book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        for row in book[sheet].iter_rows():
            for cell in row:
                if cell.data_type == "f" and (cell.row, cell.column) in blanks:
                    raise DataInspectionError(
                        f"{sheet}!{cell.coordinate} is a formula without a cached result. "
                        "Recalculate and save the workbook in Excel before importing."
                    )
    finally:
        book.close()


def _read_xlsx(path: Path, sheet_name: str | None) -> tuple[list[str], str, list[list[Any]]]:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = list(workbook.sheetnames)
        selected = sheet_name or sheets[0]
        if selected not in sheets:
            raise DataInspectionError(f"Excel worksheet does not exist: {selected}")
        worksheet = workbook[selected]
        rows = []
        blanks = set()
        for row in worksheet.iter_rows():
            values = []
            for cell in row:
                # Missing cells have no coordinate. Cached empty strings carry
                # a string type. Neither needs a second pass over the sheet.
                if cell.value is None and cell.data_type == "n" and hasattr(cell, "row"):
                    blanks.add((cell.row, cell.column))
                values.append(_normalize_cell(cell.value))
            rows.append(values)
    finally:
        workbook.close()
    if blanks:
        _check_formula_cache(path, selected, blanks)
    return sheets, selected, rows


def _read_xls(path: Path, sheet_name: str | None) -> tuple[list[str], str, list[list[Any]]]:
    import xlrd

    workbook = xlrd.open_workbook(path, on_demand=True)
    try:
        sheets = workbook.sheet_names()
        selected = sheet_name or sheets[0]
        if selected not in sheets:
            raise DataInspectionError(f"Excel worksheet does not exist: {selected}")
        sheet = workbook.sheet_by_name(selected)
        rows = [
            [_normalize_cell(value) for value in sheet.row_values(row)]
            for row in range(sheet.nrows)
        ]
        return sheets, selected, rows
    finally:
        workbook.release_resources()


def _has_header(rows: list[list[Any]]) -> bool:
    if len(rows) < 2:
        return False
    first = rows[0]
    second = rows[1]
    return (
        all(value is None or isinstance(value, str) for value in first)
        and any(first)
        and any(isinstance(value, (int, float)) and not isinstance(value, bool) for value in second)
    )


def _rectangular(rows: Iterable[list[Any]]) -> list[list[Any]]:
    materialized = [list(row) for row in rows]
    width = max((len(row) for row in materialized), default=0)
    return [row + [None] * (width - len(row)) for row in materialized]


def _profile(label: str, values: list[Any], index: int) -> dict[str, Any]:
    non_empty = [value for value in values if value is not None]
    numeric = [
        value
        for value in non_empty
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]
    text = [value for value in non_empty if isinstance(value, str)]
    if numeric and text:
        inferred = "mixed"
    elif numeric:
        inferred = "numeric"
    elif text:
        inferred = "text"
    else:
        inferred = "empty"
    return {
        "index": index,
        "label": label,
        "inferred_type": inferred,
        "non_empty_count": len(non_empty),
        "numeric_count": len(numeric),
        "text_count": len(text),
        "missing_count": len(values) - len(non_empty),
        "first_non_empty": non_empty[0] if non_empty else None,
        "last_non_empty": non_empty[-1] if non_empty else None,
        "unique_count": len({str(value) for value in non_empty}),
    }


@dataclass
class SourceTable:
    sheets: list[str]
    sheet: str
    labels: list[str] | None
    rows: list[list[Any]]


def read_source(path: Path, sheet_name: str | None, has_header: bool | None) -> SourceTable:
    """Use the same sheet, values and header inference in preflight and import."""
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        sheets, rows = _read_delimited(path)
        selected = "Data"
        if sheet_name not in {None, selected}:
            raise DataInspectionError(f"Delimited data has no worksheet named: {sheet_name}")
    elif suffix in {".xlsx", ".xlsm"}:
        sheets, selected, rows = _read_xlsx(path, sheet_name)
    elif suffix == ".xls":
        sheets, selected, rows = _read_xls(path, sheet_name)
    else:
        raise DataInspectionError(f"Unsupported data source extension: {suffix or '<none>'}")

    rows = _rectangular(rows)
    header = _has_header(rows) if has_header is None else bool(has_header)
    labels = None
    if header and rows:
        labels = ["" if value is None else str(value) for value in rows.pop(0)]
    return SourceTable(sheets, selected, labels, rows)


def inspect_data_source(
    source_path: str | Path,
    *,
    sheet_name: str | None = None,
    has_header: bool | None = None,
) -> dict[str, Any]:
    """Inspect one local tabular source without opening or activating Origin."""

    path = Path(source_path).expanduser().resolve()
    if not path.is_file():
        raise DataInspectionError(f"Data source does not exist: {path}")
    table = read_source(path, sheet_name, has_header)
    data = table.rows
    width = len(data[0]) if data else len(table.labels or [])
    labels = [label or f"Column {i + 1}" for i, label in enumerate(table.labels or [""] * width)]
    profiles = [
        _profile(label, [row[index] for row in data], index) for index, label in enumerate(labels)
    ]
    duplicates = sorted(label for label, count in Counter(labels).items() if count > 1)
    return {
        "source_path": str(path),
        "source_sha256": sha256_file(path),
        "file_type": path.suffix.lower().lstrip("."),
        "sheets": table.sheets,
        "selected_sheet": table.sheet,
        "has_header": table.labels is not None,
        "rows": len(data),
        "columns": len(labels),
        "labels": labels,
        "duplicate_labels": duplicates,
        "column_profiles": profiles,
    }
