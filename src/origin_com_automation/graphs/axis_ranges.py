"""Build readable, outward-rounded Origin axis limits without changing the data."""

from __future__ import annotations

import math
import sys
from collections.abc import Iterable
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from ..com.worksheet_support import is_missing_cell


def _extent(values: Iterable[Any], log: bool) -> tuple[float, float]:
    low, high = math.inf, -math.inf
    for cell in values:
        if cell is None or isinstance(cell, bool):
            continue
        try:
            number = float(cell)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(number) or is_missing_cell(number) or (log and number <= 0):
            continue
        if number < low:
            low = number
        if number > high:
            high = number
    if low > high:
        raise ValueError(
            "No positive finite values for log10 axis" if log else "No finite axis values"
        )
    return low, high


def nice_range(
    values: Iterable[Any],
    *,
    scale: str = "linear",
    include_zero: bool = False,
    padding: float = 0.06,
    ticks: int = 6,
) -> tuple[float, float, float]:
    """Return raw limits and a major increment (in exponents for log10).

    Aim for roughly 'ticks' labels. Padding is a fraction of the visible span
    on each side. Linear one-sided data can be anchored at zero, e.g. for bars.
    Ignore missing cells and nonpositive log samples without altering the input.
    """
    if scale not in {"linear", "log10"}:
        raise ValueError("scale must be linear or log10")
    if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks < 2:
        raise ValueError("ticks must be an integer of at least two")
    if not math.isfinite(padding) or padding < 0:
        raise ValueError("padding must be finite and nonnegative")

    log = scale == "log10"
    first, last = _extent(values, log)
    if log:
        start, end = math.log10(first), math.log10(last)
    elif include_zero:
        start, end = min(0.0, first), max(0.0, last)
    else:
        start, end = first, last

    # Decimal arithmetic only on the two extrema avoids cancellation and
    # prevents a binary rounding error from adding a whole extra interval.
    low, high = Decimal(str(start)), Decimal(str(end))
    if not log and include_zero and low == high == 0:
        high = Decimal(1)
    elif low == high:
        radius = Decimal("0.5") if log else abs(low) / 10 or Decimal(1)
        low, high = low - radius, high + radius
    else:
        margin = (high - low) * Decimal(str(padding))
        if log or not include_zero or low != 0:
            low -= margin
        if log or not include_zero or high != 0:
            high += margin

    # Do not ask Origin to draw adjacent labels closer than float resolution.
    resolution = Decimal(str(max(math.ulp(start), math.ulp(end))))
    target = max(resolution, (high - low) / (ticks - 1))
    whole_decades = log and high - low >= 3
    if whole_decades:
        target = max(target, Decimal(1))
    unit = Decimal(10) ** target.adjusted()
    candidates = [unit * k for k in (1, 2, Decimal("2.5"), 5, 10)]
    if whole_decades:
        candidates = [v for v in candidates if v == v.to_integral_value()]
    step = min((v for v in candidates if v >= resolution), key=lambda v: abs(v - target))
    low = (low / step).to_integral_value(rounding=ROUND_FLOOR) * step
    high = (high / step).to_integral_value(rounding=ROUND_CEILING) * step

    limit = sys.float_info.max
    if log:
        # Clamp only outside representable powers of ten. Include the original
        # endpoints even if a floating-point log/power round trip lost an ulp.
        left = float(Decimal(10) ** max(low, -324))
        right = float(Decimal(10) ** min(high, 309))
        return (
            max(math.ulp(0.0), min(first, left)),
            min(limit, max(last, right)),
            min(limit, float(step)),
        )
    return max(-limit, float(low)), min(limit, float(high)), min(limit, float(step))
