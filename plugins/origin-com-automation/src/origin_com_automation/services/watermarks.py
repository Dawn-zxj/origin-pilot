"""Conservative detection of Origin demo-license watermarks in graph exports."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import numpy as np
from PIL import Image


def _runs(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    changes = np.diff(np.r_[False, mask, False].astype(np.int8))
    return np.where(changes == 1)[0], np.where(changes == -1)[0]


def _inspect_raster(path: Path) -> dict[str, Any]:
    with Image.open(path) as image:
        pixels = np.asarray(image.convert("RGB"))
    height, width = pixels.shape[:2]
    cyan = (pixels[:, :, 0] <= 32) & (pixels[:, :, 1] >= 223) & (pixels[:, :, 2] >= 223)
    ratio = float(np.count_nonzero(cyan) / cyan.size)
    row_counts = cyan.sum(axis=1)
    starts, ends = _runs(row_counts >= max(20, int(width * 0.03)))
    lengths = ends - starts
    substantial = lengths >= 10
    starts = starts[substantial]
    lengths = lengths[substantial]
    gaps = np.diff(starts)
    # Repeated solid cyan bars are common in valid plots. Text strokes leave
    # gaps within each horizontal band and vary across successive scanlines.
    irregular_rows = sum(
        np.ptp(row_counts[start : start + length]) > 0
        for start, length in zip(starts, lengths, strict=True)
    )
    repeated_bands = (
        irregular_rows >= 4
        and len(lengths) >= 5
        and float(np.median(lengths)) >= 10
        and float(np.std(lengths) / max(float(np.mean(lengths)), 1.0)) <= 0.15
        and len(gaps) >= 4
        and float(np.std(gaps) / max(float(np.mean(gaps)), 1.0)) <= 0.15
    )
    x_coverage = float(np.count_nonzero(cyan.any(axis=0)) / width)
    y_coverage = float(np.count_nonzero(cyan.any(axis=1)) / height)
    detected = bool(
        0.003 <= ratio <= 0.08 and repeated_bands and x_coverage >= 0.15 and y_coverage >= 0.10
    )
    return {
        "status": "detected" if detected else "not_detected",
        "detector": "origin_cyan_repeated_band_v1",
        "evidence": {
            "cyan_ratio": ratio,
            "repeated_band_count": int(len(lengths)),
            "median_band_height": float(np.median(lengths)) if len(lengths) else 0.0,
            "x_coverage": x_coverage,
            "y_coverage": y_coverage,
            "dimensions": [width, height],
        },
    }


def _inspect_text(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        try:
            with path.open("rb") as stream:
                text = " ".join(page.extract_text() for page in PdfReader(stream).pages)
        except PyPdfError as exc:
            return {
                "status": "indeterminate",
                "detector": "pdf_text_error",
                "evidence": {"reason": str(exc)},
            }
    else:
        root = ElementTree.parse(path).getroot()
        text = " ".join(
            "".join(item.itertext())
            for item in root.iter()
            if item.tag.rsplit("}", 1)[-1] == "text"
        )
    occurrences = len(re.findall(r"\bd\s*e\s*m\s*o\b", text, flags=re.IGNORECASE))
    status = "detected" if occurrences >= 3 else "not_detected"
    return {
        "status": status if text.strip() else "indeterminate",
        "detector": f"origin_{path.suffix.lower()[1:]}_demo_text_v1",
        "evidence": {"demo_occurrences": occurrences},
    }


def inspect_export_watermark(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    suffix = source.suffix.lower()
    try:
        if suffix in {".png", ".tif", ".tiff"}:
            return _inspect_raster(source)
        if suffix in {".pdf", ".svg"}:
            return _inspect_text(source)
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        return {
            "status": "indeterminate",
            "detector": "artifact_decode_error",
            "evidence": {"reason": str(exc)},
        }
    return {
        "status": "indeterminate",
        "detector": "unsupported_artifact_type",
        "evidence": {"suffix": suffix},
    }
