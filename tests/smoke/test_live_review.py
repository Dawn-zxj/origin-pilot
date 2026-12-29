"""Opt-in checks of human-readable, editable results on an isolated Origin instance."""

import os

import pytest

from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.tools.health import count_origin_processes
from origin_com_automation.workflows.executor import execute_figure
from origin_com_automation.workflows.figurespec import FigureSpec, figure_spec_digest


def checked(result):
    assert result.success, result.to_dict()
    return result.data


class Context:
    def stage(self, *args, **kwargs):
        pass


@pytest.mark.smoke
@pytest.mark.integration
def test_readable_import_and_analysis_chain(tmp_path):
    if os.getenv("ORIGIN_LIVE_SMOKE") != "1" or count_origin_processes():
        pytest.skip("Requires opt-in and no open Origin session")
    source = tmp_path / "instrument.csv"
    source.write_text(
        "Voltage (V),Very long current label (A),Sample ID\n"
        "1,1.2345678912E-13,A1\n2,2.34567891E-13,A2\n3,4.25e-13,A3\n"
        "4,5.25e-13,A4\n5,6.25e-13,A5\n6,8.3e-13,A6\n"
    )
    project = tmp_path / "review.opju"
    ref = "[Raw]Sheet1"
    base = dict(backend="python", worksheet_ref=ref, x_column="A")
    spec = FigureSpec.model_validate(
        dict(
            route="data_to_project",
            input=dict(path=str(source), worksheet_ref="Raw", source_mode="snapshot"),
            analyses=[
                dict(
                    **base,
                    id="s",
                    method="smooth",
                    y_column="B",
                    output_column="Smoothed",
                ),
                dict(
                    **base,
                    id="d",
                    method="derivative",
                    y_column="Smoothed",
                    options={"derivative_method": "central"},
                    output_column="Slope",
                ),
            ],
            plots=[
                dict(
                    id="curves",
                    graph_type="line",
                    roles=dict(x="A", y=["B", "Smoothed"]),
                    graph_name="Curves",
                    style={"theme": "paper"},
                )
            ],
            outputs={"project_path": str(project)},
            qa=dict(critical_columns=["D", "E"], minimum_rows=6, reopen_project=True),
        )
    )
    origin = OriginController()
    outcome = execute_figure(
        origin, spec, expected_digest=figure_spec_digest(spec), context=Context()
    )
    assert outcome["success"], outcome
    assert outcome["analyses"]["d"]["output_column"]["count"] == 4
    checked(origin.start(visible=False, attach=False))
    try:
        checked(origin.open_project(source_path=str(project)))

        def inspect():
            app = origin._require_app()
            sheet = app.FindWorksheet(ref)
            visible = sheet.Parent.Show
            app.Execute("win -a Raw;")
            return dict(
                show=visible,
                width=app.LTVar("wks.col2.width"),
                label=sheet.Columns.Item(4).LongName,
            )

        layout = checked(origin._submit(inspect))
        assert layout["show"] and layout["width"] >= 28 and layout["label"] == "Slope", layout
        rows = checked(origin.read_worksheet(ref, data_format="variant"))["values"]
        assert rows[0][1] == pytest.approx(1.2345678912e-13, abs=1e-25)
        assert rows[0][4] is None and rows[1][4] is not None and rows[5][4] is None
        checked(
            origin.configure_graph(graph_name="Curves", options={"style": {"auto_layout": True}})
        )
        link = checked(
            origin.import_data(
                file_path=str(source),
                worksheet_name="Linked",
                source_mode="linked",
                has_header=True,
            )
        )
        assert link["layout"]["page_visible"] and link["layout"]["widths"][1] >= 28
        for kind, roles in (
            ("box", dict(y=["B", "D"])),
            ("violin", dict(y=["B", "D"])),
            ("histogram", dict(y="A")),
            ("errorbar", dict(x="A", y="B", y_error="D")),
        ):
            graph = checked(
                origin.create_graph(
                    graph_type=kind, roles={"worksheet": ref, **roles}, allow_unverified=True
                )
            )
            checked(
                origin.export_graph(
                    graph_name=graph["graph_name"],
                    output_path=str(tmp_path / (kind + ".png")),
                    export_format="png",
                )
            )
        checked(origin.write_worksheet(ref, [[12.0]], row=0, column=0))
        assert checked(origin.read_worksheet(ref))["values"][0][0] == 12
    finally:
        checked(origin.shutdown())
