from types import SimpleNamespace

import pytest

from origin_com_automation.com.imports import _display_width, _finish_import
from origin_com_automation.graphs.catalog import validate_graph_request
from origin_com_automation.graphs.style import GraphStyle
from origin_com_automation.workflows.figurespec import FigureAnalysis


def test_display_width_counts_wide_characters_and_preserves_existing_sheets():
    assert _display_width("样品编号和电流密度", []) >= 21
    assert _display_width("", [1.23456789123456e-16]) >= 20
    assert _display_width("X" * 100, []) == 42
    page = SimpleNamespace(Show=0)
    commands = []
    sheet = SimpleNamespace(Parent=page, Execute=commands.append)
    _finish_import({}, sheet, [[1]], ["x"], "existing_worksheet")
    assert not commands and not page.Show
    result = _finish_import({}, sheet, [[1]], ["x"], "new_workbook")
    assert result.data["layout"]["page_visible"] and "wks.col1.width" in commands[0]


def test_distribution_roles_and_ordered_palettes():
    for kind in ("box", "violin"):
        assert validate_graph_request(kind, dict(y=["A", "B"]))["plot_id"] == 206
    with pytest.raises(ValueError):
        validate_graph_request("errorbar", dict(x="A", y="B"))
    with pytest.raises(ValueError):
        validate_graph_request("box", dict(y="A", group="B"))
    for palette in ("diverging_bias", "sequential_viridis"):
        style = GraphStyle(palette=palette)
        assert len(set(style.colors(12))) == 12
        assert style.colors(2) == [style.colors()[0], style.colors()[-1]]


def test_only_aligned_outputs_can_be_appended():
    fields = dict(id="fit", worksheet_ref="Raw", x_column="A", y_column="B", output_column="Fitted")
    with pytest.raises(ValueError):
        FigureAnalysis(**fields, method="linear_fit")
    with pytest.raises(ValueError):
        FigureAnalysis(**fields, method="fft", backend="python")
    assert FigureAnalysis(**fields, method="linear_fit", backend="python").output_column == "Fitted"


def test_shipped_templates_check_legacy_and_unicode_names(tmp_path):
    from origin_com_automation.graphs.templates import installed_template

    assert installed_template(tmp_path, "violin", "Violin") is None
    (tmp_path / "HeatMap.otp").touch()
    assert installed_template(tmp_path, "heatmap", "Heat_Map") == "HeatMap"
    (tmp_path / "Heat_Map.otpu").touch()
    assert installed_template(tmp_path, "heatmap", "Heat_Map") == "Heat_Map"
