"""Translate graph references and layout requests into explicit Origin X-Functions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..objects.validation import stable_ref


class GraphLayoutError(ValueError):
    code = "GRAPH_LAYOUT_INVALID"


def graph_layer_ref(reference: str, default_page: str = "") -> tuple[str, int]:
    """Accept short page names, [Page]2, graph_page:Page:Layer2 and layer indices."""
    value = stable_ref(reference, kind="graph layer ref")
    if value.startswith("graph_page:"):
        _, page, *rest = value.split(":", 2)
        suffix = rest[0] if rest else "1"
    elif value.startswith("[") and "]" in value:
        page, suffix = value[1:].split("]", 1)
        suffix = suffix or "1"
    elif default_page:
        page, suffix = default_page, value
    else:
        page, suffix = value, "1"
    index = re.fullmatch(r"(?:layer)?([1-9]\d*)", suffix, re.IGNORECASE)
    if not index or not page or any(char in page for char in "[]:"):
        raise GraphLayoutError(f"expected a graph name and 1-based layer index: {value}")
    if default_page and page.casefold() != default_page.casefold():
        raise GraphLayoutError(f"layer {value} does not belong to {default_page}")
    return page, int(index[1])


@dataclass(frozen=True)
class LayoutPlan:
    action: str
    graph_ref: str
    source_graph_refs: tuple[str, ...]
    layer_refs: tuple[str, ...]
    position: tuple[float, float, float, float] | None
    rows: int | None
    columns: int | None
    command: str
    expected_layer_delta: int
    page: str
    target_layer: int
    indices: tuple[int, ...]
    sources: tuple[tuple[str, int], ...]


def build_layout_plan(
    *,
    action: str,
    graph_ref: str,
    source_graph_refs: list[str] | None = None,
    layer_refs: list[str] | None = None,
    position: list[float] | None = None,
    rows: int | None = None,
    columns: int | None = None,
) -> LayoutPlan:
    action = action.strip().lower()
    page, target_layer = graph_layer_ref(graph_ref)
    sources = tuple(graph_layer_ref(item) for item in source_graph_refs or ())
    if len({name.casefold() for name, _ in sources}) != len(sources):
        raise GraphLayoutError("source graph refs must be unique")
    indices = tuple(graph_layer_ref(item, page)[1] for item in layer_refs or ())
    if len(set(indices)) != len(indices):
        raise GraphLayoutError("layer refs must be distinct")
    if action == "grid" or (action == "merge" and (rows is not None or columns is not None)):
        if not rows or not columns or rows < 1 or columns < 1:
            raise GraphLayoutError(f"{action} requires positive rows and columns")
        if rows * columns < (len(indices) if action == "grid" else len(sources)):
            raise GraphLayoutError("grid capacity is smaller than the requested layout")

    target = f'igp:="{page}"'
    normalized_position = None
    if action in {"add_layer", "dual_y", "inset"}:
        kind = {"add_layer": "normal", "dual_y": "righty", "inset": "insetdata"}[action]
        if action == "inset":
            if len(sources) > 1 or not position or len(position) != 4:
                raise GraphLayoutError("inset requires a position and at most one source layer")
            normalized_position = tuple(float(value) for value in position)
            left, top, right, bottom = normalized_position
            if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
                raise GraphLayoutError("position must be ordered inside normalized page bounds")
            if not sources:
                sources = ((page, target_layer),)
            # insetdata only copies the active layer, never an arbitrary source graph.
            if sources[0] != (page, target_layer):
                kind = "inset"
        command = f"layadd {target} type:={kind} activate:=1;"
    elif action == "grid":
        command = f"layarrange {target} row:={rows} col:={columns};"
    elif action == "merge":
        if not sources:
            raise GraphLayoutError("merge requires source graph refs")
        expression = "+char(10)$+".join(f'"{name}"' for name, _ in sources)
        dimensions = f" row:={rows} col:={columns}" if rows and columns else ""
        command = (
            f"merge_graph option:=specified graphs:={expression} keep:=1 arrange:=1{dimensions};"
        )
    elif action == "link_axes":
        if len(indices) != 2:
            raise GraphLayoutError("link_axes requires parent and child layer refs")
        command = (
            f"laylink {target} igl:={indices[0]} destlayers:={indices[1]} "
            "XAxis:=1 YAxis:=1 unit:=link;"
        )
    elif action == "extract":
        if not indices:
            raise GraphLayoutError("extract requires at least one layer ref")
        selection = ",".join(map(str, indices))
        command = f'layextract {target} layer:="{selection}" keep:=1 fullpage:=1;'
    else:
        raise GraphLayoutError("unsupported graph layout action")
    return LayoutPlan(
        action=action,
        graph_ref=graph_ref,
        source_graph_refs=tuple(source_graph_refs or ()),
        layer_refs=tuple(layer_refs or ()),
        position=normalized_position,
        rows=rows,
        columns=columns,
        command=command,
        expected_layer_delta=int(action in {"add_layer", "dual_y", "inset"}),
        page=page,
        target_layer=target_layer,
        indices=indices,
        sources=sources,
    )
