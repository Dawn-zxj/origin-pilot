"""Version checks shared by COM adapters."""

from __future__ import annotations

import re


def _origin_version_tuple(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    # A marketing year (e.g. OriginPro 2021) is not a COM major version.
    match = re.search(r"(?<![\d.])(\d{1,2})\.(\d+)", str(value))
    if not match:
        return None
    # Origin uses fractional releases: 9.8 < 9.85 < 9.9, unlike semver.
    return int(match[1]), int(match[2].ljust(2, "0"))


def _origin_version_at_least(value: str | None, minimum: tuple[int, int]) -> bool:
    parsed = _origin_version_tuple(value)
    return parsed is not None and parsed >= (minimum[0], int(str(minimum[1]).ljust(2, "0")))
