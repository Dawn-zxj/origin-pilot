import math
import sys

import pytest

from origin_com_automation.com.worksheet_support import ORIGIN_MISSING_VALUE
from origin_com_automation.graphs.axis_ranges import nice_range


def test_one_pass_input_preserves_sub_pa_window():
    samples = (None, " ", "--", True, math.inf, math.nan, ORIGIN_MISSING_VALUE, "1e-13", 1.01e-13)
    assert nice_range(iter(samples)) == (9.98e-14, 1.012e-13, 2e-16)


@pytest.mark.parametrize("sign", [-1, 1])
def test_bar_axis_starts_or_ends_at_zero(sign):
    low, high, step = nice_range([sign * n for n in (76, 100)], include_zero=True)
    assert (low, high) == ((0, 120) if sign > 0 else (-120, 0))
    assert step == 20


def test_decimal_tick_alignment_does_not_add_a_spurious_interval():
    assert nice_range([0.3, 0.8], padding=0) == (0.3, 0.8, 0.1)
    assert nice_range([0, 12.5], padding=0) == (0, 12.5, 2.5)


def test_large_offset_keeps_range_local_and_ticks_distinct():
    first = 1e15
    low, high, step = nice_range([first, first + 1])
    assert low < first < first + 1 < high
    assert high - low < 2
    assert low + step > low


@pytest.mark.parametrize("value", [-1e-16, 0.0, 4e-13, 1e18])
def test_constant_series_is_padded_proportionally(value):
    low, high, step = nice_range([value])
    assert low < value < high
    assert 0 < step < high - low
    if value:
        assert high - low < 0.5 * abs(value)


def test_log_positive_values_only_and_raw_bounds():
    values = [-1, 0, None, "bad", 1e-14, 1e-9]
    assert nice_range(values, scale="log10", include_zero=True) == (1e-15, 1e-8, 1)
    low, high, step = nice_range([1, 1.5], scale="log10")
    assert 0 < low < 1 < 1.5 < high
    assert 0 < step < 1


@pytest.mark.parametrize("scale", ["linear", "log10"])
def test_limits_are_finite_at_float_extremes(scale):
    tiny, large = math.ulp(0.0), sys.float_info.max
    for samples in ([tiny], [large], [tiny, large]):
        low, high, step = nice_range(samples, scale=scale)
        assert all(math.isfinite(v) for v in [low, high, step])
        assert low <= min(samples) <= max(samples) <= high
        assert low < high and step > 0
        if scale == "log10":
            assert low > 0


@pytest.mark.parametrize(
    "values, options",
    [
        ([], {}),
        ([math.nan, math.inf, None, ORIGIN_MISSING_VALUE], {}),
        ([-1, 0], {"scale": "log10"}),
        ([1], {"scale": "unsupported"}),
        ([1], {"ticks": 1}),
        ([1], {"padding": math.nan}),
        ([1], {"padding": -0.1}),
    ],
)
def test_invalid_axis_inputs(values, options):
    with pytest.raises(ValueError):
        nice_range(values, **options)
