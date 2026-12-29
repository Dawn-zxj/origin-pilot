"""Compose the README panels from four Origin SVG exports. Optional extra: resvg-py."""

import argparse
import re
from pathlib import Path

import resvg_py

PANELS = [
    (
        "Calibration",
        "Linear calibration",
        "线性校准",
        "Slope  0.758",
        "斜率  0.758",
        "#2452CF",
        "#EAF0FF",
    ),
    ("Spectrum", "Spectral smoothing", "光谱平滑", "31 points", "31 点窗口", "#7431CA", "#F2EBFF"),
    ("Frequency", "FFT spectrum", "FFT 频谱", "Peak  30 Hz", "主峰  30 Hz", "#007D70", "#DAF7F2"),
    ("Transfer", "Transfer curves", "转移特性", "Log scale", "对数坐标", "#C13262", "#FFEAF1"),
]


DISTRIBUTIONS = [
    ("Boxes", "Box plots", "箱形图", "4 batches", "4 组样本", "#1D55CD", "#EAF0FF"),
    ("Distribution", "Particle sizes", "粒径分布", "n = 1,000", "1,000 颗粒", "#C44417", "#FFECE4"),
    ("Angular", "Polar response", "极坐标响应", "6 lobes", "六瓣图案", "#7731D5", "#F2EBFF"),
    ("Heat", "Intensity map", "强度热图", "90 × 90", "90 × 90", "#007D70", "#DAF7F2"),
]


def render(source: Path, output: Path, zh: bool, panels):
    width, height = 1240, 1080
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" rx="25" fill="#101C31"/>',
    ]
    for i, (name, en, cn, metric, translated, color, tint) in enumerate(panels):
        x = 20 + i % 2 * 608
        y = 20 + i // 2 * 528
        raw = (source / f"{name}.svg").read_text(encoding="utf8")
        chart = raw[raw.index("<svg ") :]
        chart = re.sub(
            r'width="[^"]+" height="[^"]+"',
            'x="16" y="75" width="560" height="424"',
            chart,
            count=1,
        )
        chart = re.sub(r'(id="|url\(#|href="#)([\w.-]+)', rf"\g<1>g{i}_\2", chart)
        title = cn if zh else en
        badge = translated if zh else metric
        svg.append(f'''<g transform="translate({x},{y})" font-family="Segoe UI, Microsoft YaHei, sans-serif">
          <rect width="592" height="512" rx="15" fill="white"/>
          <rect x="25" y="26" width="7" height="29" rx="3" fill="{color}"/>
          <text x="48" y="51" font-size="31" font-weight="bold" fill="#11213B">{title}</text>
          <rect x="393" y="19" width="174" height="44" rx="22" fill="{tint}"/>
          <text x="480" y="49" text-anchor="middle" font-size="22" font-weight="bold" fill="{color}">{badge}</text>
          {chart}</g>''')
    svg.append("</svg>")
    output.write_bytes(resvg_py.svg_to_bytes(svg_string="".join(svg), width=2480, dpi=96))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("distributions", type=Path)
    args = parser.parse_args()
    dest = Path(__file__).resolve().parents[1] / "assets"
    for lang, zh in [("", False), (".zh-CN", True)]:
        render(args.source, dest / f"gallery{lang}.png", zh, PANELS)
        render(args.distributions, dest / f"distributions{lang}.png", zh, DISTRIBUTIONS)
