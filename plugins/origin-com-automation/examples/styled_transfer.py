"""Run an editable three-series Origin example with synthetic measurements."""

from pathlib import Path
import math
from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.tools.health import count_origin_processes
from origin_com_automation.workflows.figurespec import FigureSpec, compile_figure_spec
from origin_com_automation.workflows.executor import execute_figure


class Progress:
    def stage(self, stage_id, *, mutation):
        print(stage_id, flush=True)


def run(folder: Path, *, repair=False):
    if count_origin_processes():
        raise RuntimeError("Exit Origin before the isolated demo")
    folder.mkdir(parents=True, exist_ok=False)
    csv = folder / "transfer.csv"
    csv.write_text(
        "Voltage,Control,Coated,Annealed\n"
        + "".join(
            f"{i / 10:.1f},"
            + ",".join(
                f"{0.002 + peak / (1 + math.exp(-(i / 10 - turn) / 0.44)):.6g}"
                for peak, turn in [(1.5, 0.8), (2.4, 1.1), (3.35, 1.35)]
            )
            + "\n"
            for i in range(-10, 41)
        ),
        encoding="ascii",
    )
    style = dict(
        theme="paper",
        frame=True,
        x=dict(title="Gate voltage", unit="V", limits=[-1.2, 4.2], step=1),
        y=dict(title="Drain current", unit="mA", include_zero=True),
        palette=["#185F98", "#D45432", "#07836E"],
    )
    exports = [
        dict(
            graph_id="main",
            path=str(folder / f"transfer.{fmt}"),
            format=fmt,
            **({"repair_text_overlines": True} if repair and fmt == "svg" else {}),
        )
        for fmt in ("png", "svg", "pdf")
    ]
    spec = FigureSpec.model_validate(
        dict(
            route="data_to_project",
            input=dict(
                path=str(csv), worksheet_ref="Transfer", source_mode="snapshot", has_header=True
            ),
            plots=[
                dict(
                    id="main",
                    graph_type="line_symbol",
                    roles=dict(x=0, y=[1, 2, 3]),
                    graph_name="TransferPlot",
                    style=style,
                )
            ],
            outputs=dict(project_path=str(folder / "transfer.opju"), exports=exports),
            qa=dict(
                minimum_rows=51,
                critical_columns=["A", "B", "C", "D"],
                expected_colors=style["palette"],
                reopen_project=True,
            ),
        )
    )
    (folder / "spec.json").write_text(
        spec.model_dump_json(indent=2, exclude_none=True), encoding="utf8"
    )
    plan = compile_figure_spec(spec, origin_version=None)
    result = execute_figure(
        OriginController(), spec, expected_digest=plan["digest"], context=Progress()
    )
    if not result["success"]:
        raise RuntimeError(result)
    print(result["styles"], result["stage_ms"], result["warnings"])
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    parser.add_argument("--repair-2024-svg", action="store_true")
    args = parser.parse_args()
    run(args.new_directory.resolve(), repair=args.repair_2024_svg)
