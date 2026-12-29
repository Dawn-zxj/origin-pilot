"""Regressions for graph-layout false positives and mixed-version exports."""

import hashlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.graphs.layout import GraphLayoutError, build_layout_plan
from origin_com_automation.services.watermarks import inspect_export_watermark


class GraphPages(list):
    def Item(self, item):
        if isinstance(item, str):
            return next((page for page in self if page.Name == item), None)
        return self[item]


class GraphApp:
    Version = "9.8.0.200"

    def __init__(self):
        self.GraphPages = GraphPages([
            SimpleNamespace(Name="G", Layers=SimpleNamespace(Count=2)),
            SimpleNamespace(Name="H", Layers=SimpleNamespace(Count=1)),
        ])
        self.commands = []
        self.effect = lambda script: True
        self.layer = 1

    def Execute(self, script):
        self.commands.append(script)
        if match := re.search(r"page.active=(\d+)", script):
            self.layer = int(match[1])
            return True
        return self.effect(script)

    def FindGraphLayer(self, name):
        return SimpleNamespace(DataPlots=[SimpleNamespace(Range="Book1_B")])

    def LTVar(self, name):
        return {
            "layer.link": 1, "layer.x.link": 1, "layer.y.link": 0,
            "layer.left": 5.0, "layer.top": 10.0, "layer.width": 50.0, "layer.height": 55.0,
        }[name]


@pytest.fixture
def controller():
    instance = OriginController(worker=SimpleNamespace(submit=lambda fn, timeout: fn()))
    instance._session_id = instance.sessions.register(progid="Origin.Application", pid=1, owned=True).session_id
    instance._app = GraphApp()
    instance._origin_version = instance._app.Version
    return instance


@pytest.mark.parametrize(("action", "kwargs"), [
    ("dual_y", {}),
    ("inset", {"position": [0.2, 0.2, 0.4, 0.4]}),
    ("add_layer", {}),
    ("grid", {"rows": 1, "columns": 2}),
    ("link_axes", {"layer_refs": ["1", "[G]2"]}),
    ("extract", {"layer_refs": ["1"]}),
    ("merge", {"source_graph_refs": ["G", "[H]1"]}),
])
def test_layout_rejects_command_success_without_requested_effect(controller, action, kwargs):
    result = controller.manage_graph_layout(action=action, graph_ref="[G]1", **kwargs)
    assert result.error_code == "GRAPH_LAYOUT_UNCONFIRMED", result.to_dict()
    assert result.data["verification"]["verified"] is False


def test_layout_normalizes_target_and_checks_parent(controller):
    def add_layer(script):
        assert script == 'layadd igp:="G" type:=righty activate:=1;'
        controller._app.GraphPages[0].Layers.Count += 1
        return True

    controller._app.effect = add_layer
    assert controller.manage_graph_layout(action="dual_y", graph_ref="[G]1").success
    wrong_parent = controller.manage_graph_layout(action="dual_y", graph_ref="graph_page:G:Layer2")
    assert wrong_parent.error_code == "GRAPH_LAYOUT_UNCONFIRMED"


def test_inset_reads_external_source_and_confirms_data_and_position(controller):
    def effect(script):
        if script.startswith("layadd"):
            controller._app.GraphPages[0].Layers.Count += 1
        return True

    controller._app.effect = effect
    result = controller.manage_graph_layout(
        action="inset", graph_ref="G", source_graph_refs=["H"], position=[0.05, 0.1, 0.55, 0.65]
    )
    assert result.success, result.to_dict()
    assert "layer -ic H 1;" in controller._app.commands
    assert result.data["verification"]["inset_plots"] == ["Book1_B"]


def test_layout_preflight_uses_actual_page_size_and_normalized_refs(controller):
    with pytest.raises(GraphLayoutError, match="unique"):
        build_layout_plan(action="merge", graph_ref="G", source_graph_refs=["H", "[h]1"])
    with pytest.raises(GraphLayoutError, match="distinct"):
        build_layout_plan(action="link_axes", graph_ref="G", layer_refs=["1", "[G]1"])
    for action, params in [
        ("add_layer", {"graph_ref": "[G]3"}),
        ("extract", {"graph_ref": "G", "layer_refs": ["[H]1"]}),
        ("grid", {"graph_ref": "G", "rows": 1, "columns": 1}),
        ("inset", {"graph_ref": "G", "source_graph_refs": ["Absent"], "position": [0, 0, 1, 1]}),
    ]:
        result = controller.manage_graph_layout(action=action, **params)
        assert not result.success
    assert controller._app.commands == []


def test_legacy_routes_fail_before_mutation(controller, tmp_path):
    svg = controller.export_graph(graph_name="G", output_path=str(tmp_path / "g.svg"), export_format="svg")
    assert svg.error_code == "UNSUPPORTED_EXPORT_FOR_VERSION"
    template = tmp_path / "line.otp"
    template.write_bytes(b"template")
    otp = controller.apply_graph_template(
        graph_ref="[G]1", template_path=str(template),
        expected_sha256=hashlib.sha256(b"template").hexdigest()
    )
    assert otp.error_code == "GRAPH_TEMPLATE_UNSUPPORTED_ON_VERSION"
    assert not otp.data["command_executed"]
    assert controller._app.commands == []


def _render(controller, writer):
    def execute(script):
        destination = Path(re.search(r'path:="([^"]+)"', script)[1])
        suffix = re.search(r"type:=(\w+)", script)[1]
        writer(destination / f"graph.{suffix}")
        return True
    controller._app.effect = execute


def test_export_does_not_accept_stale_or_mislabeled_files(controller, tmp_path):
    target = tmp_path / "graph.png"
    target.write_bytes(b"previous")
    for writer in [lambda _: None, lambda p: p.write_bytes(b"bad"),
                   lambda p: Image.new("RGB", (5, 5)).save(p, format="JPEG")]:
        _render(controller, writer)
        result = controller.export_graph(
            graph_name="G", output_path=str(target), export_format="png", overwrite="replace"
        )
        assert result.error_code == "EXPORT_VALIDATION_FAILED", result.to_dict()
        assert target.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("kind", ["png", "tiff", "svg"])
def test_valid_export_renames_with_exact_extension(controller, tmp_path, kind):
    controller._origin_version = "10.1.0.178"
    target = tmp_path / f"g[1].{kind}"
    target.write_bytes(b"existing")
    _render(controller, lambda path: path.write_text("<svg><text>labels</text></svg>")
            if kind == "svg" else Image.new("RGB", (5, 5)).save(path))
    result = controller.export_graph(
        graph_name="G", output_path=str(target), export_format=kind, overwrite="rename"
    )
    assert result.success, result.to_dict()
    assert result.data["watermark"]["status"] == "not_detected"
    assert Path(result.data["path"]) == tmp_path / f"g[1]1.{kind}"
    assert target.read_bytes() == b"existing"


@pytest.mark.parametrize("kind", ["png", "tiff"])
def test_repeated_text_like_bands_are_distinct_from_solid_bars(tmp_path, kind):
    path = tmp_path / f"image.{kind}"
    image = Image.new("RGB", (500, 500), "white")
    draw = ImageDraw.Draw(image)
    for y in range(10, 500, 75):
        draw.rectangle((20, y, 120, y + 12), fill="cyan")
    image.save(path)
    assert inspect_export_watermark(path)["status"] == "not_detected"
    for y in range(10, 500, 75):
        draw.rectangle((60, y + 2, 100, y + 10), fill="white")
    image.save(path)
    assert inspect_export_watermark(path)["status"] == "detected"


def _pdf(path, text):
    writer = PdfWriter()
    page = writer.add_blank_page(250, 250)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 10 Tf 15 20 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = content
    writer.write(path)


def test_watermarked_export_retained_only_as_diagnostic(controller, tmp_path):
    target = tmp_path / "report.pdf"
    target.write_bytes(b"previous")
    _render(controller, lambda p: _pdf(p, "D E M O Demo DEMO"))
    result = controller.export_graph(
        graph_name="G", output_path=str(target), export_format="pdf", overwrite="replace"
    )
    assert result.error_code == "LICENSE_WATERMARK_DETECTED", result.to_dict()
    assert result.artifacts[0].kind == "watermarked_graph_export"
    assert Path(result.artifacts[0].path).is_file()
    assert target.read_bytes() == b"previous"
    _render(controller, lambda p: _pdf(p, "demonstration demo demo"))
    normal = controller.export_graph(
        graph_name="G", output_path=str(target), export_format="pdf", overwrite="replace"
    )
    assert normal.success
    assert normal.data["watermark"]["status"] == "not_detected"


@pytest.mark.parametrize(("kind", "roles", "prefix"), [
    ("polar", {"angle": 0, "radius": 1}, "plotxy iy:=[Book]Data!(A,B) plot:=192"),
    ("scatter_3d", {"x": 0, "y": 1, "z": 2}, "plotxyz iz:=[Book]Data!(A,B,C) plot:=240"),
    ("ternary", {"a": 2, "b": 1, "c": 0}, "plotxyz iz:=[Book]Data!(C,B,A) plot:=245"),
])
def test_special_graph_binds_requested_sheet_and_returns_real_page(controller, kind, roles, prefix):
    app = controller._app
    app.FindWorksheet = lambda name: SimpleNamespace(Cols=3) if name == "[Book]Data" else None
    request = dict(graph_type=kind, roles={**roles, "worksheet": "[Book]Data"},
                   graph_name="Requested", allow_unverified=True)
    noop = controller.create_graph(**request)
    assert noop.error_code == "GRAPH_CREATE_UNCONFIRMED"
    assert app.commands[-1].startswith(prefix)

    def create(script):
        app.GraphPages.append(SimpleNamespace(Name="Actual", Layers=[
            SimpleNamespace(DataPlots=SimpleNamespace(Count=1))
        ]))
        return True

    app.effect = create
    result = controller.create_graph(**request)
    assert result.success, result.to_dict()
    assert result.data["graph_name"] == "Actual"
    assert result.data["graph_id"] == "[Actual]1"
    assert result.data["status"] == "supported_unverified"


def test_invalid_suffix_does_not_create_any_file(controller, tmp_path):
    result = controller.export_graph(
        graph_name="G", output_path=str(tmp_path / "source.opju"),
        export_format="png", overwrite="replace"
    )
    assert result.error_code == "INVALID_EXPORT_PATH"
    assert not controller._app.commands
    assert not list(tmp_path.iterdir())


def test_inconclusive_vector_watermark_warns_and_preserves_artifact(controller, tmp_path):
    controller._origin_version = "10.1"
    _render(controller, lambda path: path.write_text("<svg><path/></svg>"))
    result = controller.export_graph(
        graph_name="G", output_path=str(tmp_path / "plot.svg"), export_format="svg"
    )
    assert result.success
    assert result.warnings
    assert result.data["watermark"]["status"] == "indeterminate"
