import pytest

from origin_com_automation.graphs.layout import GraphLayoutError, build_layout_plan


def test_inset_and_dual_y_layouts_have_bounded_positions():
    inset = build_layout_plan(
        action="inset",
        graph_ref="Graph1",
        source_graph_refs=["Graph2"],
        position=[0.58, 0.55, 0.95, 0.93],
    )
    assert inset.expected_layer_delta == 1
    assert inset.position == (0.58, 0.55, 0.95, 0.93)
    dual = build_layout_plan(action="dual_y", graph_ref="Graph1")
    assert 'layadd igp:="Graph1" type:=righty' in dual.command


def test_layout_rejects_invalid_position_and_duplicate_sources():
    with pytest.raises(GraphLayoutError, match="position"):
        build_layout_plan(
            action="inset",
            graph_ref="Graph1",
            source_graph_refs=["Graph2"],
            position=[0.8, 0.2, 0.1, 0.9],
        )
    with pytest.raises(GraphLayoutError, match="unique"):
        build_layout_plan(
            action="merge", graph_ref="Graph1", source_graph_refs=["Graph2", "Graph2"]
        )


def test_grid_layout_requires_explicit_capacity():
    plan = build_layout_plan(
        action="grid", graph_ref="Graph1", rows=2, columns=2, layer_refs=["1", "2", "3"]
    )
    assert plan.rows == 2 and plan.columns == 2
    with pytest.raises(GraphLayoutError, match="capacity"):
        build_layout_plan(
            action="grid", graph_ref="Graph1", rows=1, columns=2, layer_refs=["1", "2", "3"]
        )


@pytest.mark.parametrize("actual_type, verified", [(201, True), (202, False)])
def test_empty_native_inset_rebuilds_exact_xy_ranges_and_checks_type(
    monkeypatch, actual_type, verified
):
    from unittest.mock import Mock, call

    from origin_com_automation.com import graph_layout

    app = Mock()
    app.GraphPages.Item.return_value.Name = "Graph2"
    app.Execute.return_value = True
    target = app.FindGraphLayer.return_value
    plan = build_layout_plan(
        action="inset",
        graph_ref="Graph1",
        source_graph_refs=["Graph2"],
        position=[0.55, 0.55, 0.9, 0.9],
    )
    binding = {"x": ("B_C", 1, 5), "y": ("B_B", 1, 5), "plot_type": 201}
    monkeypatch.setattr(graph_layout, "_plot_refs", lambda *args: [])
    monkeypatch.setattr(
        graph_layout,
        "_xy_bindings",
        Mock(side_effect=[[binding], [dict(binding, plot_type=actual_type)]]),
    )
    monkeypatch.setattr(
        graph_layout,
        "_worksheet_column_catalog",
        lambda app: [
            {"dataset_name": "B_B", "sheet": "sheet", "index": 1},
            {"dataset_name": "B_C", "sheet": "sheet", "index": 2},
        ],
    )
    state = {}
    assert graph_layout._copy_inset(app, plan, 2, state) is verified
    assert state["copy_method"] == "DataRange"
    data = app.NewDataRange.return_value
    assert data.Add.call_args_list == [
        call("X", "sheet", 1, 2, 5, 2),
        call("Y", "sheet", 1, 1, 5, 1),
    ]
    target.DataPlots.Add.assert_called_once_with(data, 201)
