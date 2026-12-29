"""Publish only a newly rendered, structurally valid graph export."""

from __future__ import annotations

import os
from itertools import count
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image

SUPPORTED_EXPORTS = {"png", "tif", "tiff", "pdf", "svg"}


def normalize_export_format(kind: str) -> str:
    normalized = kind.strip().lower().lstrip(".")
    if normalized not in SUPPORTED_EXPORTS:
        raise ValueError(f"Unsupported graph export format: {kind}")
    return "tif" if normalized == "tiff" else normalized


def export_suffixes(kind: str) -> set[str]:
    normalized = normalize_export_format(kind)
    return {".tif", ".tiff"} if normalized == "tif" else {f".{normalized}"}


def validate_export_path(path: str | Path, *, kind: str) -> Path:
    fmt = normalize_export_format(kind)
    output = Path(path).expanduser().resolve()
    if output.suffix.lower() not in export_suffixes(fmt):
        raise ValueError(f"Unexpected extension for {fmt} export: {output}")
    if fmt == "svg":
        try:
            root = ElementTree.parse(output).getroot()
        except ElementTree.ParseError as exc:
            raise ValueError("Invalid SVG XML") from exc
        if root.tag.rsplit("}", 1)[-1] != "svg":
            raise ValueError("Expected an SVG root element")
    elif fmt == "pdf":
        with output.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError("Missing PDF header")
            stream.seek(max(0, output.stat().st_size - 1024))
            if b"%%EOF" not in stream.read():
                raise ValueError("Incomplete PDF export")
    else:
        with Image.open(output) as image:
            if image.format != {"png": "PNG", "tif": "TIFF"}[fmt]:
                raise ValueError(f"Expected {fmt} data, received {image.format}")
            image.verify()
    return output


def publish_export(staged: Path, target: Path, overwrite: str) -> Path:
    """Commit a verified file on the same volume without racing other exporters."""
    if overwrite == "replace":
        return staged.replace(target)
    for index in count():
        candidate = target if not index else target.with_stem(f"{target.stem}{index}")
        try:
            if os.name == "nt":
                # Windows rename never replaces an existing destination.
                staged.rename(candidate)
            else:
                os.link(staged, candidate)
                staged.unlink()
        except FileExistsError:
            if overwrite != "rename":
                raise
        else:
            return candidate
    raise AssertionError("unreachable")
