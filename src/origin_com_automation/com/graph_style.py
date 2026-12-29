"""Apply native graph styles. Only this adapter touches Origin objects."""

from __future__ import annotations

import math
from typing import Any

from ..graphs.axis_ranges import nice_range
from ..graphs.style import AxisStyle, GraphStyle
from .graph_data import _execute_graph_commands
from .graph_support import SCALE_TYPES
from .project_support import safe_attr
from .worksheet_io import _column_variant_values, _worksheet_column
from .worksheet_support import is_missing_cell


def _number(cell: Any) -> float | None:
    try:
        value = float(cell)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and not is_missing_cell(value) else None


def _bounds(axis: AxisStyle, values: list[float], scale: str, zero: bool):
    low, high, step = nice_range(
        axis.limits or values,
        scale=scale,
        include_zero=axis.include_zero or (zero and not axis.limits),
        padding=0 if axis.limits else axis.padding,
        ticks=axis.ticks,
    )
    if axis.limits:
        low, high = axis.limits
    elif scale == "log10":
        # Origin labels whole decades even if its readback accepts a fractional step.
        low = max(5e-324, 10.0 ** max(-324, math.floor(math.log10(low))))
        high = 10.0 ** math.ceil(math.log10(high)) if high <= 1e308 else high
        step = max(1, round(step))
    elif values and not (axis.include_zero or zero):
        first, last = min(values), max(values)
        if last > first:
            # Keep an extra tick from wasting a quarter of the plot on each side.
            pad = max(axis.padding, 0.025) * (last - first) if axis.padding else 0
            low = max(low, first - pad) if first - low > 0.65 * step else low
            high = min(high, last + pad) if high - last > 0.65 * step else high
    step = axis.step or step
    span = math.log10(high) - math.log10(low) if scale == "log10" else high - low
    if span / step > 100:
        raise ValueError("Tick increment would draw more than 100 intervals")
    return (low, high, step)


def _caption(col: Any) -> tuple[str, str]:
    name = safe_attr(col, "LongName") or safe_attr(col, "Name") or ""
    return str(name), str(safe_attr(col, "Units") or "")


def prepare_style(
    style: GraphStyle, sheet: Any, x: int, ys: list[int], kind: str
) -> dict[str, Any]:
    """Read only bound columns and count only drawable XY pairs in the limits."""
    style.check_count(len(ys))
    axes = (style.x, style.y)
    scales = [
        a.scale or ("log10" if kind == "loglog" or i == 1 and kind == "semilog" else "linear")
        for i, a in enumerate(axes)
    ]
    columns = [_worksheet_column(sheet, i) for i in (x, *ys)]
    names = [_caption(col) for col in columns]
    end = int(sheet.Rows) - 1
    if end < 0:
        raise ValueError("Cannot style an empty data range")
    xs = [_number(v) for v in _column_variant_values(columns[0], 0, end)]
    warnings = []
    samples = []
    extents: list[list[float]] = [[], []]
    longest = 0
    for index, col in enumerate(columns[1:], 1):
        points = []
        nonpositive = 0
        for xv, cell in zip(xs, _column_variant_values(col, 0, end)):
            yv = _number(cell)
            if xv is None or yv is None:
                continue
            if (scales[0] == "log10" and xv <= 0) or (scales[1] == "log10" and yv <= 0):
                nonpositive += 1
                continue
            points.append((xv, yv))
        if not points:
            raise ValueError(f"Series {index} has no drawable numeric XY pairs")
        if nonpositive:
            warnings.append(f"Series {index}: {nonpositive} nonpositive pairs excluded by log10")
        longest = max(longest, len(points))
        samples.extend(points[:: max(1, math.ceil(len(points) / 500))])
        for i, axis in enumerate(axes):
            low = min(p[i] for p in points)
            high = max(p[i] for p in points)
            extents[i].extend([low, high])
            if axis.limits and (low < axis.limits[0] or high > axis.limits[1]):
                warnings.append(f"Series {index}: explicit {'xy'[i]} limits crop data")
    ranges = [
        _bounds(a, extents[i], scales[i], i == 1 and kind == "bar") for i, a in enumerate(axes)
    ]
    captions = [
        names[0],
        names[1]
        if len(ys) == 1
        else ("", names[1][1] if len({u for _, u in names[1:]}) == 1 else ""),
    ]
    titles = []
    for axis, (name, units) in zip(axes, captions, strict=True):
        title = axis.title or name
        unit = axis.unit if axis.unit is not None else (units if not axis.title else "")
        titles.append(f"{title} ({unit})" if title and unit else title)
    return dict(
        scales=scales,
        ranges=ranges,
        samples=samples,
        longest=longest,
        warnings=warnings,
        titles=titles,
        labels=style.series_labels or [n or f"Series {i}" for i, (n, _) in enumerate(names[1:], 1)],
    )


def _fraction(value, limits, scale):
    lo, hi, _ = limits
    if scale == "log10":
        value, lo, hi = map(math.log10, (value, lo, hi))
    return (value - lo) / (hi - lo)


def _corner(info, width, height):
    counts = dict.fromkeys(("top_left", "top_right", "bottom_left", "bottom_right"), 0)
    for point in info["samples"]:
        x, y = (_fraction(point[i], info["ranges"][i], info["scales"][i]) for i in (0, 1))
        if not (0 <= x <= 1 and 0 <= y <= 1):
            continue
        for key in counts:
            dx = x if key.endswith("left") else 1 - x
            dy = y if key.startswith("bottom") else 1 - y
            if dx < width + 0.06 and dy < height + 0.06:
                counts[key] += 1
    return min(counts, key=counts.get)


def _run(layer, commands):
    _execute_graph_commands(layer, commands, "Origin rejected graph styling")


def _legend(app, layer, style, info, size):
    mode = style.legend
    if mode == "auto" and not info and style.series_labels:
        mode = "top_right"
    if mode == "auto" and not info:
        return "keep"
    if mode == "keep":
        return mode
    labels = info["labels"] if info else style.series_labels
    if mode == "hide" or (mode == "auto" and len(labels) == 1 and not style.series_labels):
        _run(layer, ["label -r legend;"])
        return "hide"
    _run(layer, ["legend;"])
    if labels:
        layer.GraphObjects.Item("Legend").Text = "\n".join(
            f"\\l({i}) {name}" for i, name in enumerate(labels, 1)
        )
    _run(
        layer,
        [f"legend.font=font({style.font});legend.fsize={size};legend.background=0;legend.vgap=12;"],
    )
    var = app.LTVar
    page_w, page_h = var("page.width"), var("page.height")
    left, top = var("layer.left") * page_w / 100, var("layer.top") * page_h / 100
    w, h = var("layer.width") * page_w / 100, var("layer.height") * page_h / 100
    lw, lh = var("legend.width"), var("legend.height")
    if mode == "auto":
        mode = _corner(info, lw / w, lh / h)
    if info and (lw > w * 0.94 or lh > h * 0.94):
        info["warnings"].append(
            "Legend exceeds layer bounds. Shorten labels or reduce legend_size."
        )
    x = left + 0.03 * w if mode.endswith("left") else left + 0.97 * w - lw
    y = top + 0.03 * h if mode.startswith("top") else top + 0.97 * h - lh
    _run(layer, [f"legend.left={round(x)};legend.top={round(y)};"])
    return mode


def apply_style(app, layer, style: GraphStyle, info=None, kind=None):
    count = int(layer.DataPlots.Count)
    style.check_count(count)
    page = layer.Parent
    # LTVar reads the active layer, whereas Execute can target a hidden page.
    _run(app, [f"win -a {page.Name};page.active={int(layer.Index) + 1};"])
    tick, title, legend, width, marker = style.sizes()
    commands = []
    if info and not style.marker_size and kind == "line_symbol":
        marker = min(marker, max(3.5, 205 / info["longest"]))
    if info:
        commands.append("layer.left=19;layer.top=8;layer.width=75;layer.height=74;")
    warnings = info["warnings"] if info else []
    for i, (key, obj, axis) in enumerate((("x", "XB", style.x), ("y", "YL", style.y))):
        prefix = f"layer.{key}"
        scale = info["scales"][i] if info else axis.scale
        if scale:
            commands.append(f"{prefix}.type={SCALE_TYPES[scale]};")
        limits = info["ranges"][i][:2] if info else axis.limits
        step = info["ranges"][i][2] if info else axis.step
        if limits:
            commands.append(f"{prefix}.from={limits[0]};{prefix}.to={limits[1]};")
        if step:
            commands.append(f"{prefix}.inc={step};")
        commands.extend(
            [
                f"{prefix}.label.pt={tick};{prefix}.label.font=font({style.font});",
                f"{prefix}.thickness=1.6;{prefix}.ticks=1;{prefix}.showopposite={int(style.frame)};",
                f"{obj}.font=font({style.font});{obj}.fsize={title};",
            ]
        )
    colors = style.colors()
    used = []
    if not style.preserve_series:
        if count > len(colors):
            warnings.append("Palette repeats. Check series labels and marker shapes.")
        for i in range(count):
            color = colors[i % len(colors)]
            used.append(color)
            ref = f"set %({i + 1},@D)"
            commands.append(f'{ref} -c color("{color}");')
            if kind == "bar":
                commands.append(f'{ref} -pfb color("{color}");')
            if kind != "scatter" and kind != "bar":
                commands.append(f"{ref} -w {round(width * 1000)};")
            if kind in {"scatter", "line_symbol"} or style.marker_size:
                commands.append(f"{ref} -z {marker};")
            if kind in {"scatter", "line_symbol"}:
                commands.append(f"{ref} -k {(2, 1, 3, 5, 4, 6, 7)[i % 7]};")
    _run(layer, commands)
    for i, (obj, axis) in enumerate((("XB", style.x), ("YL", style.y))):
        text = info["titles"][i] if info else axis.title
        if not info and axis.unit:
            text = (text or layer.GraphObjects.Item(obj).Text) + f" ({axis.unit})"
        if text:
            layer.GraphObjects.Item(obj).Text = text
            _run(layer, [f"{obj}.show=1;"])
        elif info and obj == "YL":
            # A multi-quantity graph must not inherit the first series as its axis title.
            _run(layer, ["YL.show=0;"])
    position = _legend(app, layer, style, info, legend)
    actual = {}
    for i, key in enumerate("xy"):
        bounds = [app.LTVar(f"layer.{key}.{attr}") for attr in ("from", "to", "inc")]
        actual[key] = bounds
        expected = info["ranges"][i] if info else getattr(style, key).limits
        if expected and not all(math.isclose(a, b, rel_tol=1e-6) for a, b in zip(bounds, expected)):
            raise ValueError(f"Origin returned {key} range {bounds}, expected {expected}")
    return dict(theme=style.theme, colors=used, axes=actual, legend=position, warnings=warnings)
