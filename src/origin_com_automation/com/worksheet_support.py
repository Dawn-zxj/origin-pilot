"""Stateless worksheet value and range helpers."""

from __future__ import annotations

import math
from typing import Any, Iterable

ORIGIN_DATA_FORMAT_NUMERIC = 0
ORIGIN_DATA_FORMAT_TEXT = 1
ORIGIN_DATA_FORMAT_TEXT_NUMERIC = 9
ORIGIN_MISSING_VALUE = -1.23456789e-300


def is_missing_cell(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value == ""
    if isinstance(value, float):
        if math.isnan(value):
            return True
        return math.isclose(value, ORIGIN_MISSING_VALUE, rel_tol=0.0, abs_tol=1e-315)
    return False


def normalize_cell(value: Any) -> Any:
    return None if is_missing_cell(value) else value


def column_profile(values: Iterable[Any]) -> dict[str, int]:
    numeric = text = missing = non_empty = 0
    for value in values:
        if is_missing_cell(value):
            missing += 1
            continue
        non_empty += 1
        if isinstance(value, str):
            text += 1
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric += 1
    return {
        "non_empty_count": non_empty,
        "numeric_count": numeric,
        "text_count": text,
        "missing_count": missing,
    }


def column_data_format(values: Iterable[Any]) -> int:
    profile = column_profile(values)
    if profile["text_count"] and profile["numeric_count"]:
        return ORIGIN_DATA_FORMAT_TEXT_NUMERIC
    if profile["text_count"]:
        return ORIGIN_DATA_FORMAT_TEXT
    return ORIGIN_DATA_FORMAT_NUMERIC


def cells_equal(expected: Any, actual: Any) -> bool:
    expected = normalize_cell(expected)
    actual = normalize_cell(actual)
    if expected is None or actual is None:
        return expected is actual
    if (
        isinstance(expected, (int, float))
        and not isinstance(expected, bool)
        and isinstance(actual, (int, float))
        and not isinstance(actual, bool)
    ):
        # An absolute 1e-12 tolerance turns sub-pA currents into false zeroes.
        if isinstance(expected, int) or isinstance(actual, int):
            return expected == actual
        return math.isclose(expected, actual, rel_tol=1e-12)
    return type(expected) is type(actual) and expected == actual


def matrix_mismatches(
    expected: list[list[Any]], actual: list[list[Any]], *, limit: int = 10
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for row_index, row in enumerate(expected):
        for column_index, expected_value in enumerate(row):
            present = row_index < len(actual) and column_index < len(actual[row_index])
            actual_value = actual[row_index][column_index] if present else None
            if not present or not cells_equal(expected_value, actual_value):
                mismatches.append(
                    {
                        "row_offset": row_index,
                        "column_offset": column_index,
                        "expected": expected_value,
                        "actual": actual_value,
                    }
                )
                if len(mismatches) >= limit:
                    return mismatches
    return mismatches


def worksheet_reference(identifier: str) -> str:
    if identifier.startswith("worksheet_page:"):
        parts = identifier.split(":", 2)
        if len(parts) == 3:
            return f"[{parts[1]}]{parts[2]}"
    return identifier
