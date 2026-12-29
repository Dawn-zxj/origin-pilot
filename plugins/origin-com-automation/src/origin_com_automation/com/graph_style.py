"""Apply native graph styles. Only this adapter touches Origin objects."""

from __future__ import annotations

import math
from typing import Any

from ..graphs.axis_ranges import nice_range
from ..graphs.style import AxisStyle, GraphStyle
from .graph_data import _execute_graph_commands, _worksheet_column_catalog
from .graph_layout import _xy_bindings
from .graph_support import DATA_BINDING_PLOT_TYPES, SCALE_TYPES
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


def _bar_bounds(axis, positions, categorical):
    """Include the full end bars, retaining Origin's row-number text ticks."""
    low, high = min(positions), max(positions)
    if categorical or low == high:
        slot = 1.0
    else:
        slot = min(x - low for x in positions if x > low)
        slot = min(slot, min(high - x for x in positions if x < high))
    if not axis.limits:
        low, high = low - slot / 2, high + slot / 2
        if axis.include_zero:
            low, high = min(0, low), max(0, high)
    else:
        low, high = axis.limits
    step = axis.step or slot * max(
        1, math.ceil((high - low) / slot / (20 if categorical else axis.ticks))
    )
    if (high - low) / step > 100:
        raise ValueError("Tick increment would draw more than 100 intervals")
    return low, high, step


def prepare_style(
    style: GraphStyle,
    sheet: Any,
    x: int,
    ys: list[int],
    kind: str,
    *,
    rows: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Read only bound columns and count only drawable XY pairs in the limits."""
    style.check_count(len(ys))
    axes = (style.x, style.y)
    scales = [
        a.scale
        or ("log10" if kind == "loglog" or i == 1 and kind == "semilog" else "linear")
        for i, a in enumerate(axes)
    ]
    columns = [_worksheet_column(sheet, i) for i in (x, *ys)]
    names = [_caption(col) for col in columns]
    start, end = rows if rows else (0, int(sheet.Rows) - 1)
    if end < start:
        raise ValueError("Cannot style an empty data range")
    raw_x = _column_variant_values(columns[0], start, end)
    # Origin uses 1-based worksheet rows for text labels (FAQ-207). Do not
    # recode the source or compress missing rows into a new set of categories.
    categorical = kind == "bar" and all(
        isinstance(v, str) or is_missing_cell(v) for v in raw_x
    )
    if categorical and scales[0] != "linear":
        raise ValueError("Text categories require a linear X axis")
    xs = [
        float(row) if categorical and not is_missing_cell(v) else _number(v)
        for row, v in enumerate(raw_x, start + 1)
    ]
    warnings = []
    samples = []
    sample_lines = []
    bar_positions: set[float] = set()
    extents: list[list[float]] = [[], []]
    longest = 0
    for index, col in enumerate(columns[1:], 1):
        points = []
        nonpositive = 0
        for xv, cell in zip(xs, _column_variant_values(col, start, end)):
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
            warnings.append(
                f"Series {index}: {nonpositive} nonpositive pairs excluded by log10"
            )
        longest = max(longest, len(points))
        sample = points[:: max(1, math.ceil(len(points) / 500))]
        if sample[-1] != points[-1]:
            sample.append(points[-1])
        samples.extend(sample)
        if kind == "bar":
            bar_positions.update(x for x, _ in points)
        elif kind != "scatter":
            sample_lines.extend(zip(sample, sample[1:]))
        for i, axis in enumerate(axes):
            low = min(p[i] for p in points)
            high = max(p[i] for p in points)
            extents[i].extend([low, high])
            if axis.limits and (low < axis.limits[0] or high > axis.limits[1]):
                warnings.append(f"Series {index}: explicit {'xy'[i]} limits crop data")
    ranges = [
        _bar_bounds(a, bar_positions, categorical)
        if i == 0 and kind == "bar" and scales[i] == "linear"
        else _bounds(
            a, extents[i], scales[i], i == 1 and kind == "bar" and scales[i] == "linear"
        )
        for i, a in enumerate(axes)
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
        sample_lines=sample_lines,
        bars=kind == "bar",
        longest=longest,
        warnings=warnings,
        titles=titles,
        labels=style.series_labels
        or [n or f"Series {i}" for i, (n, _) in enumerate(names[1:], 1)],
    )


def _fraction(value, limits, scale):
    lo, hi, _ = limits
    if scale == "log10":
        value, lo, hi = map(math.log10, (value, lo, hi))
    return (value - lo) / (hi - lo)


def _corner(info, width, height):
    counts = dict.fromkeys(("top_left", "top_right", "bottom_left", "bottom_right"), 0)

    def project(point):
        return tuple(
            _fraction(point[i], info["ranges"][i], info["scales"][i]) for i in (0, 1)
        )

    def positions():
        for point in info["samples"]:
            x, y = project(point)
            yield x, y
            if info.get("bars"):
                baseline = (
                    0
                    if info["scales"][1] == "log10"
                    else _fraction(0, info["ranges"][1], "linear")
                )
                anchor = min(1, max(0, baseline))
                for j in range(1, 11):
                    yield x, y + (anchor - y) * j / 10
        for a, b in info.get("sample_lines", []):
            x, y = project(a)
            dx, dy = (v - u for u, v in zip((x, y), project(b)))
            steps = math.ceil(min(32, max(abs(dx), abs(dy)) * 16))
            for j in range(1, steps):
                yield x + dx * j / steps, y + dy * j / steps

    for x, y in positions():
        if not (0 <= x <= 1 and 0 <= y <= 1):
            continue
        for key in counts:
            dx = x if key.endswith("left") else 1 - x
            dy = y if key.startswith("bottom") else 1 - y
            if dx < width + 0.06 and dy < height + 0.06:
                counts[key] += 1
    best = min(counts, key=counts.get)
    if counts[best]:
        info["warnings"].append(
            "All legend corners contain data. Check the preview for overlap."
        )
    return best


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
    if mode == "hide" or (
        mode == "auto" and len(labels) == 1 and not style.series_labels
    ):
        _run(layer, ["label -r legend;"])
        return "hide"
    _run(layer, ["legend;"])
    if labels:
        layer.GraphObjects.Item("Legend").Text = "\n".join(
            f"\\l({i}) {name}" for i, name in enumerate(labels, 1)
        )
    _run(
        layer,
        [
            f"legend.font=font({style.font});legend.fsize={size};legend.background=0;legend.vgap=12;"
        ],
    )
    var = app.LTVar
    page_w, page_h = var("page.width"), var("page.height")
    left, top = var("layer.left") * page_w / 100, var("layer.top") * page_h / 100
    w, h = var("layer.width") * page_w / 100, var("layer.height") * page_h / 100
    lw, lh = var("legend.width"), var("legend.height")
    if mode == "auto":
        if labels and len(labels) >= 6 and lh > 0.48 * h and lw < 0.41 * w:
            # Interleave in row order. Keep each marker bound to its plot.
            items = [f"\\l({i}) {name}" for i, name in enumerate(labels, 1)]
            obj = layer.GraphObjects.Item("Legend")
            obj.Text = "\n".join(
                "     ".join(items[i : i + 2]) for i in range(0, len(items), 2)
            )
            if var("legend.width") > 0.94 * w:
                obj.Text = "\n".join(items)
            lw, lh = var("legend.width"), var("legend.height")
        if not style.legend_size and (lw > w * 0.94 or lh > h * 0.94):
            factor = max(0.75, min(w / max(lw, 1), h / max(lh, 1)) * 0.92)
            _run(layer, [f"legend.fsize={round(size * factor)};"])
            lw, lh = var("legend.width"), var("legend.height")
        mode = _corner(info, lw / w, lh / h)
    if info and (lw > w * 0.94 or lh > h * 0.94):
        info["warnings"].append(
            "Legend exceeds layer bounds. Shorten labels or reduce legend_size."
        )
    x = left + 0.03 * w if mode.endswith("left") else left + 0.97 * w - lw
    y = top + 0.03 * h if mode.startswith("top") else top + 0.97 * h - lh
    _run(layer, [f"legend.left={round(x)};legend.top={round(y)};"])
    return mode


def _existing_style(app, layer, style):
    """Use plotted rows, never a guessed X column or unplotted sheet tails."""
    bindings = _xy_bindings(app, layer.Parent.Name, int(layer.Index) + 1)
    if not bindings or len(bindings) != int(layer.DataPlots.Count):
        raise ValueError("auto_layout needs known XY plot bindings")
    first = bindings[0]
    if any(
        b["plot_type"] != first["plot_type"]
        or b["x"] != first["x"]
        or b["y"][1:] != first["x"][1:]
        for b in bindings
    ):
        raise ValueError(
            "auto_layout needs one plot type, shared X and aligned row ranges"
        )
    names = [first["x"][0], *(b["y"][0] for b in bindings)]
    catalog = {}
    for entry in _worksheet_column_catalog(app):
        name = entry["dataset_name"]
        if name in names:
            if name in catalog:
                raise ValueError(f"Ambiguous Origin dataset {name}")
            catalog[name] = entry
    if not all(name in catalog for name in names):
        raise ValueError("auto_layout could not resolve all plotted columns")
    sheet = catalog[names[0]]["sheet"]
    if any(entry["sheet"] is not sheet for entry in catalog.values()):
        raise ValueError("auto_layout needs columns from the same worksheet")
    x, *ys = (int(catalog[name]["index"]) for name in names)
    kind = next(
        k for k, v in DATA_BINDING_PLOT_TYPES.items() if v == first["plot_type"]
    )
    adjusted = style.model_copy(deep=True)
    for key in ("x", "y"):
        axis = getattr(adjusted, key)
        if not axis.scale:
            code = app.LTVar(f"layer.{key}.type")
            if code not in (0, 1, 2):
                raise ValueError("auto_layout requires linear or log10 axes")
            axis.scale = "log10" if code == 2 else "linear"
    info = prepare_style(adjusted, sheet, x, ys, kind, rows=first["x"][1:])
    return info, kind


def apply_style(app, layer, style: GraphStyle, info=None, kind=None):
    count = int(layer.DataPlots.Count)
    style.check_count(count)
    page = layer.Parent
    # LTVar reads the active layer, whereas Execute can target a hidden page.
    _run(app, [f"win -a {page.Name};page.active={int(layer.Index) + 1};"])
    creating = info is not None
    if not creating and style.auto_layout:
        info, kind = _existing_style(app, layer, style)
    tick, title, legend, width, marker = style.sizes()
    commands = []
    if info and not style.marker_size and kind == "line_symbol":
        marker = min(marker, max(3.5, 205 / info["longest"]))
    if creating:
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
    colors = style.colors(count)
    used = []
    if not style.preserve_series:
        occurrences: dict[str, int] = {}
        shapes = (2, 1, 3, 5, 4, 6, 7)
        for i in range(count):
            color = colors[i % len(colors)]
            repeat = occurrences.get(color.lower(), 0)
            occurrences[color.lower()] = repeat + 1
            used.append(color)
            ref = f"set %({i + 1},@D)"
            commands.append(f'{ref} -c color("{color}");')
            if kind == "bar":
                commands.append(f'{ref} -pfb color("{color}");')
                if repeat:
                    commands.append(f"{ref} -pfp {repeat % 6};")
            if repeat and kind in {"line", "line_symbol", "semilog", "loglog"}:
                commands.append(f"{ref} -d {repeat % 4};")
            if kind != "scatter" and kind != "bar":
                commands.append(f"{ref} -w {round(width * 1000)};")
            if kind in {"scatter", "line_symbol"} or style.marker_size:
                commands.append(f"{ref} -z {marker};")
            if kind in {"scatter", "line_symbol"}:
                shape = (i % len(colors) + repeat) % len(shapes)
                commands.append(f"{ref} -k {shapes[shape]};")
        capacity = {"bar": 6, "scatter": 7, "line_symbol": 28, None: 1}.get(kind, 4)
        if max(occurrences.values()) > capacity:
            warnings.append(
                "Series share visual styles. Check the legend or use a larger palette."
            )
    _run(layer, commands)
    for i, (obj, axis) in enumerate((("XB", style.x), ("YL", style.y))):
        text = info["titles"][i] if creating else axis.title
        if not creating and axis.unit:
            text = (text or layer.GraphObjects.Item(obj).Text) + f" ({axis.unit})"
        if text:
            layer.GraphObjects.Item(obj).Text = text
            _run(layer, [f"{obj}.show=1;"])
        elif creating and obj == "YL":
            # A multi-quantity graph must not inherit the first series as its axis title.
            _run(layer, ["YL.show=0;"])
    position = _legend(app, layer, style, info, legend)
    actual = {}
    for i, key in enumerate("xy"):
        bounds = [app.LTVar(f"layer.{key}.{attr}") for attr in ("from", "to", "inc")]
        actual[key] = bounds
        expected = info["ranges"][i] if info else getattr(style, key).limits
        if expected and not all(
            math.isclose(a, b, rel_tol=1e-6) for a, b in zip(bounds, expected)
        ):
            raise ValueError(
                f"Origin returned {key} range {bounds}, expected {expected}"
            )
    return dict(
        theme=style.theme, colors=used, axes=actual, legend=position, warnings=warnings
    )
