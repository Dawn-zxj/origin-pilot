import threading
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from origin_com_automation.com.graph_style import _bounds, _corner, prepare_style
from origin_com_automation.com.graph_support import graph_configuration_commands
from origin_com_automation.com.worker import SerialComWorker
from origin_com_automation.graphs.style import AxisStyle, GraphStyle
from origin_com_automation.services.svg_text import format_svg_text
from origin_com_automation.workflows.figurespec import FigureSpec, compile_figure_spec


@pytest.mark.parametrize(
    "options",
    [
        {"palette": []},
        {"palette": "not_a_palette"},
        {"palette": ["#001"]},
        {"x": {"step": 0}},
        {"y": {"limits": [1, 1]}},
        {"y": {"scale": "log10", "limits": [-1, 1]}},
        {"x": {"scale": "log10", "include_zero": True}},
        {"marker_size": float("nan")},
        {"legend": "hide", "series_labels": ["test"]},
        {"font": "Arial); exit;"},
    ],
)
def test_bad_styles_rejected_before_drawing(options):
    with pytest.raises(ValidationError):
        GraphStyle.model_validate(options)


def test_log_scale_precedes_manual_limits():
    commands = graph_configuration_commands(
        {"x_scale": "log10", "x_min": 1, "x_max": 10}, None
    )
    assert commands[0] == "layer.x.type=2;"
    for invalid in (
        {"x_scale": "ln", "x_min": 0},
        {"y_min": 10, "y_max": 1},
        {"y_max": float("inf")},
    ):
        with pytest.raises(ValueError):
            graph_configuration_commands(invalid, None)


def test_log_ticks_avoid_blank_fractional_decades():
    assert _bounds(AxisStyle(), [0.45, 4.3], "log10", False) == (0.1, 10, 1)
    assert _bounds(AxisStyle(limits=[-1, 4], step=1), [1, 3], "linear", False) == (
        -1,
        4,
        1,
    )
    with pytest.raises(ValueError, match="intervals"):
        _bounds(AxisStyle(step=0.00001), [1, 3], "linear", False)


def test_style_ignores_unpaired_and_nonpositive_samples(monkeypatch):
    from origin_com_automation.com import graph_style

    columns = [
        SimpleNamespace(LongName=k, Units=u, values=v)
        for k, u, v in [
            ("Bias", "V", [0, 1, 2, 3, 999]),
            ("Current", "A", [-1, 0, 1e-14, 1e-12, None]),
        ]
    ]
    monkeypatch.setattr(graph_style, "_worksheet_column", lambda sheet, i: columns[i])
    monkeypatch.setattr(
        graph_style, "_column_variant_values", lambda col, *args: col.values
    )
    info = prepare_style(
        GraphStyle(y={"scale": "log10"}), SimpleNamespace(Rows=5), 0, [1], "line"
    )
    assert info["titles"] == ["Bias (V)", "Current (A)"]
    assert info["ranges"][0][1] < 4
    assert info["samples"] == [(2.0, 1e-14), (3.0, 1e-12)]
    assert "2 nonpositive" in info["warnings"][0]
    assert info["ranges"][1][0] > 0


def test_auto_legend_avoids_occupied_corners_in_log_space():
    info = dict(
        samples=[(0, 900), (1, 900), (0, 1.2)],
        ranges=[(0, 1, 0.2), (1, 1000, 1)],
        scales=["linear", "log10"],
    )
    assert _corner(info, 0.25, 0.2) == "bottom_right"


def _sheet(*columns):
    def column(data):
        return SimpleNamespace(GetData=lambda fmt, start, end: data[start : end + 1])

    return SimpleNamespace(
        Rows=len(columns[0]), Cols=len(columns), Columns=list(map(column, columns))
    )


@pytest.mark.parametrize(
    ("xs", "expected"),
    [
        (["MoS2", "WS2", "WSe2"], (0.5, 3.5, 1)),
        (["001", None, "003"], (0.5, 3.5, 1)),
        ([1, 2, 3], (0.5, 3.5, 1)),
        ([10, 20, 30], (5, 35, 10)),
    ],
)
def test_bar_limits_reserve_half_slot_and_keep_text_ticks(xs, expected):
    info = prepare_style(GraphStyle(), _sheet(xs, [1, 2, 3]), 0, [1], "bar")
    assert info["ranges"][0] == expected
    assert info["ranges"][1][0] == 0


def test_bar_honors_explicit_limits_and_rejects_log_categories():
    sheet = _sheet(["A", "B"], [1, 2])
    style = GraphStyle(x={"limits": [0, 4], "step": 2})
    assert prepare_style(style, sheet, 0, [1], "bar")["ranges"][0] == (0, 4, 2)
    with pytest.raises(ValueError, match="linear"):
        prepare_style(GraphStyle(x={"scale": "log10"}), sheet, 0, [1], "bar")


def test_legend_avoids_lines_crossing_empty_corners_and_bar_interiors():
    info = dict(
        samples=[(0, 0.6), (0.4, 1)],
        sample_lines=[((0, 0.6), (0.4, 1))],
        ranges=[(0, 1, 0.2), (0, 1, 0.2)],
        scales=["linear", "linear"],
        warnings=[],
    )
    assert _corner(info, 0.25, 0.25) == "top_right"
    info.update(samples=[(0, 1), (1, 0.9)], sample_lines=[], bars=True)
    _corner(info, 0.25, 0.25)
    assert "All legend corners" in info["warnings"][0]


@pytest.mark.parametrize(
    ("kind", "suffix"),
    [("line", "-d 1;"), ("bar", "-pfp 1;"), ("scatter", "-k 1;")],
)
def test_repeated_palette_varies_pattern_or_shape(kind, suffix):
    from origin_com_automation.com.graph_style import apply_style

    scripts = []
    layer = SimpleNamespace(
        Parent=SimpleNamespace(Name="Graph1"),
        Index=0,
        DataPlots=SimpleNamespace(Count=8),
        Execute=scripts.append,
    )
    app = SimpleNamespace(Execute=scripts.append, LTVar=lambda var: 0)
    colors = [
        "#112233",
        "#223344",
        "#334455",
        "#445566",
        "#556677",
        "#667788",
        "#778899",
    ]
    apply_style(app, layer, GraphStyle(palette=colors), kind=kind)
    assert "set %(8,@D) " + suffix in "".join(scripts)


def test_existing_layer_layout_uses_bound_rows_and_existing_scale(monkeypatch):
    from origin_com_automation.com import graph_style

    sheet = _sheet([0, 1, 2, 999], [0, 1, 100, 1e12])
    layer = SimpleNamespace(
        Parent=SimpleNamespace(Name="G"), Index=0, DataPlots=SimpleNamespace(Count=1)
    )
    app = SimpleNamespace(LTVar=lambda var: 2 if var == "layer.y.type" else 0)
    binding = {"x": ("A", 1, 2), "y": ("B", 1, 2), "plot_type": 200}
    monkeypatch.setattr(graph_style, "_xy_bindings", lambda *args: [binding])
    monkeypatch.setattr(
        graph_style,
        "_worksheet_column_catalog",
        lambda app: [
            {"dataset_name": name, "sheet": sheet, "index": i}
            for i, name in enumerate("AB")
        ],
    )
    style = GraphStyle(auto_layout=True)
    info, kind = graph_style._existing_style(app, layer, style)
    assert kind == "line"
    assert info["samples"] == [(1, 1), (2, 100)]
    assert info["scales"] == ["linear", "log10"]
    assert info["ranges"][1][1] < 1e12
    assert style.y.scale is None
    binding["y"] = ("B", 0, 2)
    with pytest.raises(ValueError, match="aligned"):
        graph_style._existing_style(app, layer, style)


def test_figure_style_preflight(tmp_path):
    source = tmp_path / "xy.csv"
    source.write_text("0,1,2")
    spec = FigureSpec.model_validate(
        dict(
            route="data_to_project",
            input=dict(path=str(source)),
            plots=[
                dict(
                    id="main",
                    graph_type="line",
                    roles={"x": 0, "y": [1, 2]},
                    style={"series_labels": ["only one"]},
                )
            ],
            outputs=dict(project_path=str(tmp_path / "out.opju")),
        )
    )
    plan = compile_figure_spec(spec, origin_version=None)
    assert not plan["executor_executable"] and "series label" in plan["blockers"][0]
    spec.plots[0].style = GraphStyle()
    updated = compile_figure_spec(spec, origin_version=None)
    assert updated["executor_executable"] and updated["digest"] != plan["digest"]


def test_svg_repair_preserves_data_lines_and_is_idempotent(tmp_path):
    svg = tmp_path / "chart.svg"
    text = '<text x="10" y="200" font-size="100"><tspan xml:space="preserve">Voltage</tspan></text>'
    line = '<path d="M 10,115 L 110,115" style="stroke: black;stroke-width: 8;stroke-linecap:butt;stroke-linejoin:round" fill="none" olab:comment=""/>'
    raw = (
        '<svg xmlns:olab="urn:olab">'
        + text
        + line
        + line
        + text
        + line.replace(",115", ",140")
        + "</svg>"
    )
    svg.write_text(raw)
    assert format_svg_text(svg) == 0
    svg.write_text("<!--Generated by Origin-->" + raw)
    assert format_svg_text(svg) == 1
    assert format_svg_text(svg) == 0
    assert svg.read_text().count("data-origin-overbar") == 1
    assert svg.read_text().count("<path") == 3


def test_failed_job_releases_proxy_on_worker_even_if_caller_keeps_exception():
    events = []

    class Proxy:
        def __del__(self):
            events.append(threading.get_ident())

    def fail():
        proxy = Proxy()
        raise ValueError(type(proxy).__name__)

    worker = SerialComWorker(initialize=lambda: None, finalize=lambda: None)
    worker.start()
    try:
        sta = worker.submit(threading.get_ident)
        with pytest.raises(ValueError) as retained:
            worker.submit(fail)
        assert str(retained.value) == "Proxy"
        assert events == [sta]
    finally:
        worker.stop()
