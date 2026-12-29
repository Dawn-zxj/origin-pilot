"""Reproduce the four README figures with synthetic data and a single Origin session."""

import argparse
import csv
from pathlib import Path

import numpy as np

from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.services.analysis import run_analysis_data
from origin_com_automation.tools.health import count_origin_processes


def checked(result):
    if not result.success:
        raise RuntimeError(result.to_dict())
    return result.data


def generate(folder: Path):
    if count_origin_processes():
        raise RuntimeError("Close Origin before running this isolated example.")
    folder.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(184)
    origin = OriginController()

    def draw(name, columns, kind, palette, x, y, labels=None, legend="auto", **kwargs):
        path = folder / f"{name}.csv"
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.writer(f)
            writer.writerow(["X", *[f"Y{i}" for i in range(1, len(columns))]])
            writer.writerows(zip(*columns, strict=True))
        sheet = checked(
            origin.import_data(
                file_path=str(path), worksheet_name=name, source_mode="snapshot", has_header=True
            )
        )["worksheet_ref"]
        if name == "Calibration":
            native = checked(
                origin.run_analysis(
                    worksheet_name=sheet, method="linear_fit", x_column=0, y_column=1
                )
            )
            if not native["native_operation_created"]:
                raise RuntimeError("Native fit not created")
        style = dict(
            theme="slides", palette=palette, x=x, y=y, legend=legend, series_labels=labels, **kwargs
        )
        graph = checked(
            origin.create_plot(
                worksheet_name=sheet,
                graph_type=kind,
                x_column=0,
                y_columns=list(range(1, len(columns))),
                options={"style": style},
            )
        )["graph_name"]
        if name == "Calibration":
            checked(
                origin.configure_graph(
                    graph_name=graph, options={}, labtalk="set %(1,@D) -l 0;set %(2,@D) -k 0;"
                )
            )
        for fmt in ("png", "svg"):
            checked(
                origin.export_graph(
                    graph_name=graph,
                    output_path=str(folder / f"{name}.{fmt}"),
                    export_format=fmt,
                    repair_text_overlines=fmt == "svg",
                )
            )
        print(name, sheet, graph, flush=True)

    checked(origin.start(visible=False, attach=False))
    try:
        x = np.linspace(0, 10, 21)
        y = 0.76 * x + 0.65 + rng.normal(0, 0.33, len(x))
        fit = run_analysis_data("linear_fit", x.tolist(), y.tolist(), {})
        print("Slope", fit["slope"], "intercept", fit["intercept"])
        draw(
            "Calibration",
            [x, y, fit["fitted"]],
            "line_symbol",
            ["#234ED3", "#F84432"],
            dict(title="Concentration", unit="mg/L", limits=[-0.5, 10.5], step=2),
            dict(title="Signal", unit="mV", limits=[0, 10], step=2),
            ["Samples", "Linear fit"],
            "top_left",
            marker_size=13,
            line_width=3,
        )

        x = np.linspace(420, 720, 601)
        y = (
            0.08
            + sum(
                h * np.exp(-0.5 * ((x - c) / w) ** 2)
                for c, h, w in [(482, 0.32, 12), (562, 0.95, 19), (630, 0.6, 9)]
            )
            + rng.normal(0, 0.035, len(x))
        )
        smooth = run_analysis_data("smooth", x.tolist(), y.tolist(), dict(window=31, polyorder=3))
        draw(
            "Spectrum",
            [x, y, smooth["smoothed"]],
            "line",
            ["#CAAAFF", "#7021DA"],
            dict(title="Wavelength", unit="nm", limits=[420, 720], step=50),
            dict(title="Absorbance", limits=[-0.05, 1.5], step=0.3),
            ["Raw", "Smoothed"],
            "top_right",
            line_width=2.6,
        )

        t = np.arange(512) / 512
        signal = sum(
            a * np.sin(2 * np.pi * f * t) for f, a in [(12, 0.45), (30, 1), (48, 0.68), (65, 0.29)]
        ) + rng.normal(0, 0.6, len(t))
        fft = run_analysis_data("fft", t.tolist(), signal.tolist(), dict(sample_spacing=1 / 512))
        amplitudes = 2 * np.array(fft["magnitude"][1:81]) / len(t)
        print("Strongest bins", np.argsort(amplitudes)[-4:] + 1)
        draw(
            "Frequency",
            [fft["frequency"][1:81], amplitudes],
            "bar",
            ["#00A78F"],
            dict(title="Frequency", unit="Hz", limits=[0, 81], step=20),
            dict(title="Amplitude", unit="V", limits=[0, 1.2], step=0.3),
        )

        x = np.linspace(-2, 4, 29)
        currents = [
            1e-11 + height / (1 + np.exp(-(x - v) / 0.155))
            for height, v in [(1e-4, 2.5), (1e-5, 2), (1e-6, 1.5)]
        ]
        draw(
            "Transfer",
            [x, *currents],
            "scatter",
            ["#F15B22", "#CA277C", "#4A39CD"],
            dict(title="Gate voltage", unit="V", limits=[-2.2, 4.2], step=1),
            dict(title="Drain current", unit="A", scale="log10", limits=[1e-12, 1e-3], step=2),
            ["1.0 V", "0.5 V", "0.1 V"],
            "top_left",
            marker_size=11,
        )
        checked(origin.save_project_copy(target_path=str(folder / "Gallery.opju")))
    finally:
        checked(origin.shutdown())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    generate(parser.parse_args().new_directory.resolve())
