"""Render the plugin icons from the editable SVG master with the test extras."""

from pathlib import Path

import resvg_py

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "assets" / "origin-automation-logo.svg"


def _render(svg: str, width: int) -> bytes:
    return resvg_py.svg_to_bytes(svg_string=svg, width=width, skip_system_fonts=True)


def render_assets(output_dir: Path) -> None:
    """Export the same transparent mark for the plugin page and composer."""
    output_dir.mkdir(parents=True, exist_ok=True)
    svg = MASTER.read_text(encoding="utf-8")
    for name, size in (("logo", 512), ("composer", 128)):
        (output_dir / f"origin-automation-{name}.png").write_bytes(_render(svg, size))


def _write_qa_sheet() -> None:
    """Show the mark on light and dark surfaces down to toolbar size."""
    svg = MASTER.read_text(encoding="utf-8")
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400">',
        '<rect width="400" height="400" fill="#FAFBFF"/>',
        '<rect x="400" width="400" height="400" fill="#101624"/>',
        f'<defs><g id="logo">{svg}</g></defs>',
    ]
    for offset in (0, 400):
        for x, y, size in (
            (200, 153, 244),
            (96, 332, 84),
            (195, 332, 32),
            (257, 332, 24),
            (311, 332, 16),
        ):
            left, top = offset + x - size // 2, y - size // 2
            parts.append(
                f'<use href="#logo" transform="translate({left} {top}) scale({size / 512})"/>'
            )
    parts.append("</svg>")
    path = ROOT / "artifacts" / "brand" / "icon-qa.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_render("".join(parts), 800))


if __name__ == "__main__":
    render_assets(MASTER.parent)
    _write_qa_sheet()
