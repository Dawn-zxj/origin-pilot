"""PNG preview metrics and expected-color checks on bounded strips of pixels."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..services.watermarks import inspect_export_watermark

_STRIP_PIXELS = 512 * 1024


def _rgb(hex_color: str) -> tuple[int, ...]:
    if not re.fullmatch("#?[0-9a-fA-F]{6}", hex_color):
        raise ValueError(f"invalid expected color: {hex_color}")
    return tuple(bytes.fromhex(hex_color.removeprefix("#")))


def _background(image: Image.Image) -> tuple[int, ...]:
    """Estimate page color from the corners, composited on white."""
    w, h = image.size
    corners = Counter()
    for x in (0, w - 1):
        for y in (0, h - 1):
            rgba = image.crop((x, y, x + 1, y + 1)).convert("RGBA")
            r, g, b, a = rgba.getpixel((0, 0))
            corners[tuple(255 - ((255 - c) * a + 127) // 255 for c in (r, g, b))] += 1
    color, votes = corners.most_common(1)[0]
    return color if votes >= 3 else (255, 255, 255)


def _extend(bounds: list[int] | None, mask: np.ndarray, offset: int) -> list[int] | None:
    y = np.flatnonzero(mask.any(axis=1))
    if not y.size:
        return bounds
    x = np.flatnonzero(mask.any(axis=0))
    if bounds is None:
        return [int(x[0]), offset + int(y[0]), int(x[-1]), offset + int(y[-1])]
    return [min(bounds[0], int(x[0])), bounds[1], max(bounds[2], int(x[-1])), offset + int(y[-1])]


def _metrics(
    image: Image.Image, colors: dict[str, tuple[int, ...]], tolerance: int
) -> dict[str, Any]:
    w, h = image.size
    background = _background(image)
    counts = dict.fromkeys(colors, 0)
    step = max(1, _STRIP_PIXELS // w)
    # One byte per possible RGB value, without storing a per-pixel color table.
    seen = np.zeros(1 << 24, dtype=bool) if step < h else None
    visible_count = ink_count = unique_count = 0
    bbox = bounds = None
    max_delta = 0
    for top in range(0, h, step):
        strip = image.crop((0, top, w, min(h, top + step))).convert("RGBA")
        pixels = np.asarray(strip)
        packed = pixels.view("<u4")[:, :, 0] & 0xFFFFFF
        alpha = pixels[:, :, 3]
        visible = alpha > 0
        ink = visible & (packed != 0xFFFFFF)
        visible_count += int(np.count_nonzero(visible))
        ink_count += int(np.count_nonzero(ink))
        bbox = _extend(bbox, ink, top)

        # Match tolerances against distinct visible colors only. Antialiased text often
        # repeats the same few hundred shades across millions of exported pixels.
        palette, frequencies = np.unique(packed[visible], return_counts=True)
        if seen is None:
            unique_count = len(palette)
        else:
            unique_count += int(np.count_nonzero(~seen[palette]))
            seen[palette] = True
        if colors:
            rgb = (
                palette.astype("<u4", copy=False)
                .view(np.uint8)
                .reshape(-1, 4)[:, :3]
                .astype(np.int16)
            )
            for name, target in colors.items():
                delta = np.abs(rgb - np.asarray(target, dtype=np.int16))
                counts[name] += int(frequencies[(delta <= tolerance).all(axis=1)].sum())

        # Keep the original white-relative bbox. For clipping diagnostics, account
        # for alpha and a tinted page instead of calling every dark page cropped.
        if background == (255, 255, 255) and alpha.min() == 255:
            bounds = _extend(bounds, ink, top)
            max_delta = max(max_delta, 255 - int(pixels[:, :, :3].min()))
        else:
            canvas = Image.new("RGB", strip.size, "white")
            canvas.paste(strip, mask=strip.getchannel("A"))
            diff = np.abs(
                np.asarray(canvas).astype(np.int16) - np.asarray(background, dtype=np.int16)
            )
            max_delta = max(max_delta, int(diff.max()))
            bounds = _extend(bounds, diff.any(axis=2), top)

    margins = None
    contacts = []
    warnings = []
    if bounds is None:
        warnings.append("BLANK_PREVIEW: No contrast against the page background on white.")
    else:
        margins = dict(
            left=bounds[0], top=bounds[1], right=w - 1 - bounds[2], bottom=h - 1 - bounds[3]
        )
        contacts = [side for side, gap in margins.items() if gap == 0]
        if contacts:
            warnings.append(
                f"POSSIBLE_CLIPPING: Content touches the {', '.join(contacts)} edge(s)."
            )
        if max_delta < 32:
            warnings.append("LOW_CONTRAST: All marks are close to the page background.")
    return {
        "dimensions": [w, h],
        "nonblank_ratio": ink_count / (w * h),
        "alpha_coverage": visible_count / (w * h),
        "unique_color_count": unique_count,
        "content_bbox": bbox,
        "expected_color_pixels": counts,
        "blank": bounds is None,
        "margins_px": margins,
        "edge_contacts": contacts,
        "warnings": warnings,
    }


def inspect_png(
    path: str | Path,
    expected_colors: list[str] | None = None,
    tolerance: int = 12,
    *,
    watermark: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"PNG does not exist: {source}")
    if source.suffix.lower() != ".png":
        raise ValueError("preview inspection requires PNG")
    if tolerance < 0 or tolerance > 255:
        raise ValueError("color tolerance must be between 0 and 255")
    colors = {name: _rgb(name) for name in expected_colors or ()}
    with Image.open(source) as image:
        metrics = _metrics(image, colors, tolerance)
    return {
        "path": str(source),
        **metrics,
        "file_size": source.stat().st_size,
        "watermark": watermark if watermark is not None else inspect_export_watermark(source),
    }
