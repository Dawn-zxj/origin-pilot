"""Execute an explicit layout plan and check the resulting layers and pages."""

from __future__ import annotations

import math
import re
from typing import Any
from uuid import uuid4

from ..contracts import ResultEnvelope
from ..graphs.layout import LayoutPlan
from .graph_data import (
    _origin_data_reference,
    _plot_substitution_values,
    _worksheet_column_catalog,
)
from .project_support import collection_items, labtalk_quote, safe_attr, safe_call


def _page_layers(pages: Any, name: str) -> int:
    page = safe_call(pages, "Item", name)
    return int(safe_attr(safe_attr(page, "Layers"), "Count", 0))


def _plot_refs(app: Any, page: str, index: int) -> list[str | None]:
    layer = app.FindGraphLayer(f"[{page}]{index}")
    return [_origin_data_reference(plot) for plot in collection_items(layer.DataPlots)]


def _activate(app: Any, page: str, index: int) -> bool:
    return app.Execute(f"win -a {labtalk_quote(page)}; page.active={index};") not in (False, 0)


def _geometry(app: Any) -> dict[str, float]:
    return {key: app.LTVar(f"layer.{key}") for key in ("left", "top", "width", "height")}


def _verify_grid(app: Any, plan: LayoutPlan, state: dict[str, Any]) -> bool:
    geometries = []
    state["geometries"] = geometries
    for index in range(1, state["after_layer_count"] + 1):
        if not _activate(app, plan.page, index):
            return False
        geometry = _geometry(app)
        if any(v is None or not math.isfinite(v) for v in geometry.values()):
            return False
        if geometry["width"] <= 0 or geometry["height"] <= 0:
            return False
        geometries.append(geometry)
    positions = {(round(g["left"], 1), round(g["top"], 1)) for g in geometries}
    return (
        len(positions) == len(geometries)
        and len({x for x, _ in positions}) <= plan.columns
        and len({y for _, y in positions}) <= plan.rows
    )


def _xy_bindings(app: Any, page: str, index: int) -> list[dict[str, Any]]:
    """Read the actual axes and type, including X columns other than the designated X."""
    layer = app.FindGraphLayer(f"[{page}]{index}")
    bindings = []
    for position, plot in enumerate(collection_items(layer.DataPlots), start=1):
        data = _plot_substitution_values(app, layer, position)
        dataset = _origin_data_reference(plot)
        if not dataset or not re.fullmatch(r"[\w.]+", dataset):
            return []
        variable = f"cx{uuid4().hex[:8]}"
        try:
            if not layer.Execute(f"get {dataset} -pt {variable};"):
                return []
            plot_type = int(app.LTVar(variable))
        finally:
            layer.Execute(f"del -v {variable};")
        if plot_type not in {200, 201, 202, 203}:
            return []
        binding = {"plot_type": plot_type}
        for axis in ("x", "y"):
            name = data[f"{axis}_dataset_name"]
            rows = re.search(r"\[(\d+):(\d+)\]$", data[f"{axis}_range"] or "")
            if not name or not rows:
                return []
            binding[axis] = (name, int(rows[1]) - 1, int(rows[2]) - 1)
        bindings.append(binding)
    return bindings


def _copy_inset(app: Any, plan: LayoutPlan, child: int, state: dict[str, Any]) -> bool:
    source, index = plan.sources[0]
    short_name = app.GraphPages.Item(source).Name
    app.Execute(f"layer -ic {short_name} {index};")
    # On 10.1 a hidden source can return True without copying a single plot.
    # Never append a second copy over a partially populated destination.
    if _plot_refs(app, plan.page, child):
        state["copy_method"] = "layer -ic"
        return True
    bindings = _xy_bindings(app, source, index)
    if not bindings:
        return False
    catalog = {entry["dataset_name"]: entry for entry in _worksheet_column_catalog(app)}
    target = app.FindGraphLayer(f"[{plan.page}]{child}")
    ranges = []
    for binding in bindings:
        data = app.NewDataRange()
        for axis in ("x", "y"):
            dataset, first, last = binding[axis]
            column = catalog.get(dataset)
            if column is None:
                return False
            col = int(column["index"])
            data.Add(axis.upper(), column["sheet"], first, col, last, col)
        ranges.append((data, binding["plot_type"]))
    for data, kind in ranges:
        if target.DataPlots.Add(data, kind) is None:
            return False
    target.Execute("rescale;")
    state["copy_method"] = "DataRange"
    state["source_bindings"] = bindings
    state["inset_bindings"] = _xy_bindings(app, plan.page, child)
    return state["inset_bindings"] == bindings and _activate(app, plan.page, child)


def _verify_link(app: Any, plan: LayoutPlan, state: dict[str, Any]) -> bool:
    if plan.action == "link_axes":
        parent, child = plan.indices
    else:
        parent, child = plan.target_layer, state["after_layer_count"]
    if not _activate(app, plan.page, child):
        return False
    state.update(
        active_layer=child,
        expected_link_parent=parent,
        link_parent=app.LTVar("layer.link"),
        x_link=app.LTVar("layer.x.link"),
        y_link=app.LTVar("layer.y.link"),
    )
    if state["link_parent"] != parent:
        return False
    if plan.action == "link_axes":
        return state["x_link"] == state["y_link"] == 1
    if plan.action == "dual_y":
        return state["x_link"] == 1 and state["y_link"] == 0

    # Copy explicitly when the inset is sourced from another graph/layer.
    source, index = plan.sources[0]
    if (source, index) != (plan.page, parent):
        if not _copy_inset(app, plan, child, state):
            return False
    state["inset_plots"] = _plot_refs(app, plan.page, child)
    if state["inset_plots"] != state["source_plots"]:
        return False
    left, top, right, bottom = plan.position
    expected = dict(
        left=100 * left, top=100 * top, width=100 * (right - left), height=100 * (bottom - top)
    )
    if app.Execute(" ".join(f"layer.{k}={v};" for k, v in expected.items())) in (False, 0):
        return False
    state["geometry"] = _geometry(app)
    return all(
        state["geometry"][k] is not None and math.isclose(state["geometry"][k], v, abs_tol=0.2)
        for k, v in expected.items()
    )


def _page_snapshot(pages: Any) -> dict[str, int]:
    return {str(page.Name): int(page.Layers.Count) for page in collection_items(pages)}


def execute_layout(app: Any, plan: LayoutPlan) -> ResultEnvelope:
    pages = app.GraphPages
    before = _page_layers(pages, plan.page)
    if not before:
        return ResultEnvelope.fail("GRAPH_NOT_FOUND", f"Graph not found: {plan.page}")
    if max((plan.target_layer, *plan.indices)) > before:
        return ResultEnvelope.fail(
            "GRAPH_LAYOUT_INVALID", "Layer index exceeds the graph's layer count"
        )
    if plan.action == "grid":
        if before > plan.rows * plan.columns:
            return ResultEnvelope.fail(
                "GRAPH_LAYOUT_INVALID", "Grid capacity is smaller than the layer count"
            )
        if plan.indices and set(plan.indices) != set(range(1, before + 1)):
            return ResultEnvelope.fail(
                "GRAPH_LAYOUT_INVALID", "Grid arrangement applies to all graph layers"
            )

    state: dict[str, Any] = {"before_layer_count": before}
    for name, index in plan.sources:
        if _page_layers(pages, name) < index:
            return ResultEnvelope.fail(
                "GRAPH_NOT_FOUND", f"Source layer not found: [{name}]{index}"
            )
    if plan.action == "inset":
        plots = _plot_refs(app, *plan.sources[0])
        if not plots or not all(plots):
            return ResultEnvelope.fail(
                "GRAPH_LAYOUT_INVALID", "Inset source has no readable data plots"
            )
        state["source_plots"] = plots

    creates_pages = plan.action in {"merge", "extract"}
    if creates_pages:
        previous = _page_snapshot(pages)
    if plan.expected_layer_delta and not _activate(app, plan.page, plan.target_layer):
        return ResultEnvelope.fail("GRAPH_LAYOUT_REJECTED", "Could not activate target graph layer")
    if app.Execute(plan.command) in (False, 0):
        return ResultEnvelope.fail("GRAPH_LAYOUT_REJECTED", f"Origin rejected layout {plan.action}")

    after = _page_layers(pages, plan.page)
    state.update(
        after_layer_count=after,
        actual_layer_delta=after - before,
        created_graph_refs=[],
        command_accepted=True,
    )
    verified = after - before == plan.expected_layer_delta
    if creates_pages:
        current = _page_snapshot(pages)
        created = sorted(current.keys() - previous.keys())
        state["created_graph_refs"] = created
        state["created_layer_counts"] = [current[name] for name in created]
        state["sources_preserved"] = previous.items() <= current.items()
        if plan.action == "merge":
            expected = [sum(_page_layers(pages, name) for name, _ in plan.sources)]
        else:
            expected = [1] * len(plan.indices)
        verified = (
            verified and state["sources_preserved"] and state["created_layer_counts"] == expected
        )
    elif plan.action == "grid":
        verified = verified and _verify_grid(app, plan, state)
    elif plan.action in {"dual_y", "inset", "link_axes"}:
        verified = verified and _verify_link(app, plan, state)

    state["verified"] = verified
    data = {
        "action": plan.action,
        "graph_ref": plan.graph_ref,
        "source_graph_refs": list(plan.source_graph_refs),
        "position": list(plan.position) if plan.position else None,
        "expected_layer_delta": plan.expected_layer_delta,
        "verification": state,
    }
    if not verified:
        return ResultEnvelope.fail(
            "GRAPH_LAYOUT_UNCONFIRMED",
            f"Origin accepted {plan.action} but the requested layout could not be confirmed",
            data={**data, "partial_mutation": after != before or bool(state["created_graph_refs"])},
        )
    return ResultEnvelope.ok({**data, "status": "verified"})
