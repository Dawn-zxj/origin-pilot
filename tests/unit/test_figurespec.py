import pytest
from pydantic import ValidationError

from origin_com_automation.contracts import ResultEnvelope
from origin_com_automation.workflows.executor import execute_figure
from origin_com_automation.workflows.figurespec import FigureSpec, compile_figure_spec, figure_spec_digest


def minimal_spec(**changes):
    data = {
        "route": "data_to_project",
        "input": {"path": "C:/data/input.csv", "worksheet_ref": "[Book1]Data"},
        "plots": [
            {
                "id": "main",
                "graph_type": "scatter",
                "roles": {"worksheet": "[Book1]Data", "x": "A", "y": "B"},
                "graph_name": "MainGraph",
            }
        ],
        "outputs": {"project_path": "C:/out/result.opju", "overwrite": "error"},
        "qa": {"critical_columns": ["A", "B"], "minimum_rows": 2},
    }
    data.update(changes)
    return FigureSpec.model_validate(data)


def test_figurespec_digest_is_stable_and_changes_with_scientific_field():
    first = minimal_spec()
    same = minimal_spec()
    changed = minimal_spec(
        plots=[
            {
                "id": "main",
                "graph_type": "line",
                "roles": {"worksheet": "[Book1]Data", "x": "A", "y": "B"},
                "graph_name": "MainGraph",
            }
        ]
    )
    assert figure_spec_digest(first) == figure_spec_digest(same)
    assert figure_spec_digest(first) != figure_spec_digest(changed)


def test_figurespec_digest_changes_with_source_and_analysis_execution_modes():
    native = minimal_spec(
        analyses=[
            {
                "id": "fit",
                "method": "linear_fit",
                "worksheet_ref": "[Book1]Data",
                "x_column": "A",
                "y_column": "B",
            }
        ]
    )
    snapshot = minimal_spec(
        input={
            "path": "C:/data/input.csv",
            "worksheet_ref": "[Book1]Data",
            "source_mode": "snapshot",
        },
        analyses=[
            {
                "id": "fit",
                "method": "linear_fit",
                "worksheet_ref": "[Book1]Data",
                "x_column": "A",
                "y_column": "B",
                "backend": "python",
                "create_operation": False,
                "recalculate_mode": "none",
            }
        ],
    )

    assert native.input.source_mode == "linked"
    assert native.analyses[0].backend == "origin_native"
    assert native.analyses[0].create_operation is True
    assert native.analyses[0].recalculate_mode == "auto"
    assert figure_spec_digest(native) != figure_spec_digest(snapshot)


def test_figurespec_analysis_execution_modes_are_not_duplicated_inside_options():
    with pytest.raises(ValidationError, match="reserved"):
        minimal_spec(
            analyses=[
                {
                    "id": "fit",
                    "method": "linear_fit",
                    "worksheet_ref": "[Book1]Data",
                    "x_column": "A",
                    "y_column": "B",
                    "options": {"backend": "python"},
                }
            ]
        )


def test_figurespec_rejects_unknown_fields_and_duplicate_ids():
    with pytest.raises(ValidationError, match="Extra inputs"):
        minimal_spec(typo=True)
    with pytest.raises(ValueError, match="plot ids must be unique"):
        minimal_spec(
            plots=[
                {"id": "same", "graph_type": "line", "roles": {"worksheet": "W", "x": "A", "y": "B"}},
                {"id": "same", "graph_type": "scatter", "roles": {"worksheet": "W", "x": "A", "y": "B"}},
            ]
        )


def test_compile_marks_unverified_graph_ineligible_without_opt_in(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        plots=[
            {
                "id": "polar",
                "graph_type": "polar",
                "roles": {"worksheet": "[Book1]Data", "angle": "A", "radius": "B"},
            }
        ],
    )
    plan = compile_figure_spec(spec, origin_version="10.1.0.178")
    assert plan["executor_executable"] is False
    assert any("supported-unverified" in item for item in plan["blockers"])
    assert plan["stages"][0]["id"] == "preflight"


def test_compile_data_route_checks_input_and_output_collision(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    output = tmp_path / "result.opju"
    output.write_bytes(b"existing")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        outputs={"project_path": str(output), "overwrite": "error"},
    )
    plan = compile_figure_spec(spec, origin_version="10.1.0.178")
    assert plan["executor_executable"] is False
    assert any("already exists" in item for item in plan["blockers"])


def test_compile_exposes_connector_and_native_operation_stages(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        analyses=[
            {
                "id": "fit",
                "method": "linear_fit",
                "worksheet_ref": "[Book1]Data",
                "x_column": "A",
                "y_column": "B",
            }
        ],
        outputs={"project_path": str(tmp_path / "result.opju")},
    )

    plan = compile_figure_spec(spec, origin_version="10.1.0.178")

    assert plan["executor_executable"] is True
    stage_ids = [stage["id"] for stage in plan["stages"]]
    assert "connector" in stage_ids
    assert "native_operation" in stage_ids
    assert plan["execution_modes"] == {
        "source_mode": "linked",
        "analysis_backends": ["origin_native"],
        "native_operation_count": 1,
    }


class WorkflowController:
    origin_version = "10.1.0.178"

    def __init__(self):
        self.calls = []

    def _ok(self, name, **kwargs):
        self.calls.append((name, kwargs))
        return ResultEnvelope.ok(kwargs)

    def start(self, **kwargs):
        return self._ok("start", **kwargs)

    def import_data(self, **kwargs):
        return self._ok("import_data", **kwargs)

    def open_project(self, **kwargs):
        return self._ok("open_project", **kwargs)

    def run_analysis(self, **kwargs):
        return self._ok("run_analysis", **kwargs)

    def create_graph(self, **kwargs):
        return self._ok("create_graph", **kwargs)

    def save_project_copy(self, **kwargs):
        return self._ok("save_project_copy", **kwargs)

    def export_graph(self, **kwargs):
        return self._ok("export_graph", **kwargs)

    def read_worksheet(self, name, **kwargs):
        self.calls.append(("read_worksheet", {"name": name, **kwargs}))
        return ResultEnvelope.ok({"values": [[1, 2], [3, 4]]})

    def shutdown(self):
        return self._ok("shutdown")


class Context:
    def __init__(self):
        self.stages = []

    def stage(self, value, *, mutation=False):
        self.stages.append((value, mutation))


def test_execute_figure_follows_compiled_key_path_and_always_shuts_down(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        outputs={"project_path": str(tmp_path / "result.opju"), "overwrite": "error"},
    )
    controller = WorkflowController()
    context = Context()
    result = execute_figure(
        controller,
        spec,
        expected_digest=figure_spec_digest(spec),
        context=context,
    )
    assert result["success"] is True
    assert [name for name, _ in controller.calls] == [
        "start", "import_data", "create_graph", "save_project_copy", "read_worksheet", "shutdown"
    ]
    assert result["completed_stages"][-1] == "shutdown"


def test_execute_figure_forwards_linked_and_native_defaults(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        analyses=[
            {
                "id": "fit",
                "method": "linear_fit",
                "worksheet_ref": "[Book1]Data",
                "x_column": "A",
                "y_column": "B",
            }
        ],
        outputs={"project_path": str(tmp_path / "result.opju")},
    )
    controller = WorkflowController()

    result = execute_figure(
        controller,
        spec,
        expected_digest=figure_spec_digest(spec),
        context=Context(),
    )

    assert result["success"] is True
    imported = next(kwargs for name, kwargs in controller.calls if name == "import_data")
    analyzed = next(kwargs for name, kwargs in controller.calls if name == "run_analysis")
    assert imported["source_mode"] == "linked"
    assert analyzed["options"] == {
        "backend": "origin_native",
        "create_operation": True,
        "recalculate_mode": "auto",
    }
    assert "connector" in result["completed_stages"]
    assert "native_operation" in result["completed_stages"]


def test_execute_figure_stops_after_first_failed_stage(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "[Book1]Data"},
        outputs={"project_path": str(tmp_path / "result.opju"), "overwrite": "error"},
    )

    class FailingController(WorkflowController):
        def create_graph(self, **kwargs):
            self.calls.append(("create_graph", kwargs))
            return ResultEnvelope.fail("PLOT_FAILED", "plot failed")

    controller = FailingController()
    result = execute_figure(
        controller,
        spec,
        expected_digest=figure_spec_digest(spec),
        context=Context(),
    )
    assert result["success"] is False
    assert result["failed_stage"] == "plot"
    assert [name for name, _ in controller.calls] == ["start", "import_data", "create_graph", "shutdown"]


def snapshot_spec(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
    spec = minimal_spec(
        input={"path": str(source), "worksheet_ref": "WF", "source_mode": "snapshot"},
        analyses=[{
            "id": "fit", "method": "linear_fit", "worksheet_ref": "[WF]Sheet1",
            "x_column": 0, "y_column": 1,
        }],
        outputs={
            "project_path": str(tmp_path / "out.opju"),
            "exports": [{"graph_id": "main", "format": "png", "path": str(tmp_path / "out.png")}],
        },
    )
    spec.plots[0].roles["worksheet"] = "[WF]Sheet1"
    return spec


class SnapshotController(WorkflowController):
    def import_data(self, **kwargs):
        return self._ok("import_data", worksheet_ref="[WF]Sheet1", **kwargs)

    def create_graph(self, **kwargs):
        self.calls.append(("create_graph", kwargs))
        return ResultEnvelope.ok({"graph_name": "MainGraph2"})


def execute_spec(controller, spec):
    return execute_figure(controller, spec, expected_digest=figure_spec_digest(spec), context=Context())


def test_snapshot_preflight_checks_analysis_and_plot_before_origin(tmp_path):
    from origin_com_automation.workflows.executor import FigureExecutionError

    spec = snapshot_spec(tmp_path)
    spec.analyses[0].worksheet_ref = "[WF]input"
    spec.plots[0].roles["worksheet"] = "[WF]input"
    plan = compile_figure_spec(spec, origin_version=None)
    assert plan["resolved_input_worksheet_ref"] == "[WF]Sheet1"
    assert any("analysis fit" in message for message in plan["blockers"])
    assert any("plot main" in message for message in plan["blockers"])
    controller = SnapshotController()
    with pytest.raises(FigureExecutionError, match="Sheet1"):
        execute_spec(controller, spec)
    assert not controller.calls
    spec.input.worksheet_ref = "[WF]Sheet1"
    assert not compile_figure_spec(spec, origin_version=None)["executor_executable"]


@pytest.mark.parametrize(
    "returned, code",
    [(None, "FIGURE_INPUT_REF_UNCONFIRMED"), ("[WF2]Sheet1", "FIGURE_INPUT_REF_MISMATCH")],
)
def test_snapshot_runtime_ref_must_match_plan(tmp_path, returned, code):
    class Renamed(WorkflowController):
        def import_data(self, **kwargs):
            return self._ok("import_data", worksheet_ref=returned)

    controller = Renamed()
    result = execute_spec(controller, snapshot_spec(tmp_path))
    assert not result["success"]
    assert result["error_code"] == code
    assert result["completed_stages"] == ["preflight", "start", "shutdown"]
    assert [name for name, _ in controller.calls] == ["start", "import_data", "shutdown"]


def test_snapshot_binds_omitted_worksheet_and_checks_reopened_project(tmp_path):
    spec = snapshot_spec(tmp_path)
    del spec.plots[0].roles["worksheet"]
    spec.qa.reopen_project = True
    controller = SnapshotController()
    result = execute_spec(controller, spec)
    assert result["success"]
    assert result["analyses"]["fit"]["worksheet_name"] == "[WF]Sheet1"
    calls = dict(controller.calls)
    assert calls["import_data"]["worksheet_name"] == "WF"
    assert calls["create_graph"]["roles"]["worksheet"] == "[WF]Sheet1"
    assert calls["export_graph"]["graph_name"] == "MainGraph2"
    assert calls["open_project"]["source_path"] == spec.outputs.project_path
    assert calls["read_worksheet"]["name"] == "[WF]Sheet1"
    assert result["completed_stages"][-3:] == ["reopen", "qa", "shutdown"]


def test_linked_connector_renamed_sheet_is_used_by_all_consumers(tmp_path):
    spec = snapshot_spec(tmp_path)
    spec.input.source_mode = "linked"
    spec.input.worksheet_ref = "[WF]input"
    spec.analyses[0].worksheet_ref = "[WF]input"
    spec.plots[0].roles["worksheet"] = "WF"
    controller = SnapshotController()
    result = execute_spec(controller, spec)
    assert result["success"]
    calls = dict(controller.calls)
    assert calls["import_data"]["worksheet_name"] == "WF"
    assert calls["run_analysis"]["worksheet_name"] == "[WF]Sheet1"
    assert calls["create_graph"]["roles"]["worksheet"] == "[WF]Sheet1"
    assert calls["read_worksheet"]["name"] == "[WF]Sheet1"


def test_preflight_checks_graph_ids_formats_and_output_conflicts(tmp_path):
    spec = snapshot_spec(tmp_path)
    export = spec.outputs.exports[0]
    export.graph_id = "missing"
    export.format = "svg"
    spec.outputs.exports.append(export.model_copy())
    plan = compile_figure_spec(spec, origin_version="9.8.0.200")
    assert not plan["executor_executable"]
    for failure in ("unknown graph id", "does not match svg", "collision", "SVG export"):
        assert any(failure in message for message in plan["blockers"])


def test_workflow_never_takes_over_an_already_started_session(tmp_path):
    class Active(WorkflowController):
        def start(self, **kwargs):
            return self._ok("start", already_active=True, owned=True)

    controller = Active()
    result = execute_spec(controller, snapshot_spec(tmp_path))
    assert result["error_code"] == "SESSION_ALREADY_ACTIVE"
    assert [name for name, _ in controller.calls] == ["start"]


def test_shutdown_failure_cannot_mask_a_previous_error_or_report_success(tmp_path):
    class FailedShutdown(SnapshotController):
        def shutdown(self):
            return ResultEnvelope.fail("SHUTDOWN_UNCONFIRMED", "shutdown failed")

    spec = snapshot_spec(tmp_path)
    result = execute_spec(FailedShutdown(), spec)
    assert result["success"] is False
    assert result["failed_stage"] == "shutdown"
    spec.qa.critical_columns = ["C"]
    result = execute_spec(FailedShutdown(), spec)
    assert result["failed_stage"] == "qa"
    assert result["shutdown_error"]["error_code"] == "SHUTDOWN_UNCONFIRMED"
    assert "qa" not in result["completed_stages"]


def test_qa_checks_populated_rows_and_critical_columns(tmp_path):
    class MissingValues(SnapshotController):
        def read_worksheet(self, name, **kwargs):
            return ResultEnvelope.ok({"values": [[1, None], [None, None], [None, ""]]})

    spec = snapshot_spec(tmp_path)
    result = execute_spec(MissingValues(), spec)
    assert result["error_code"] == "FIGURE_QA_FAILED"
    assert result["data"]["rows"] == 1
    spec.qa.minimum_rows = 1
    result = execute_spec(MissingValues(), spec)
    assert result["error_code"] == "FIGURE_QA_FAILED"
    assert "column: B" in result["error_message"]


def test_expected_colors_checked_in_actual_png_exports(tmp_path):
    from PIL import Image

    spec = snapshot_spec(tmp_path)
    spec.outputs.overwrite = "replace"
    Image.new("RGB", (6, 6), "red").save(spec.outputs.exports[0].path)
    spec.qa.expected_colors = ["#ff0000"]
    result = execute_spec(SnapshotController(), spec)
    assert result["qa"]["expected_color_pixels"] == {"#ff0000": 36}
    spec.qa.expected_colors.append("#0000ff")
    result = execute_spec(SnapshotController(), spec)
    assert result["error_code"] == "FIGURE_QA_FAILED"
    assert result["data"]["#0000ff"] == 0


@pytest.mark.parametrize("exit_confirmed,changed", [(True,False),(False,False),(True,True)])
def test_restyle_cleans_only_its_unchanged_workflow_copy(tmp_path, exit_confirmed,changed):
    from pathlib import Path
    from origin_com_automation.contracts import Artifact

    source=tmp_path/"source.opju"
    source.write_bytes(b"original")
    output=tmp_path/"styled.opju"
    spec=minimal_spec(route="restyle_project",input={"path":str(source)},qa={},
        plots=[{"id":"g","graph_type":"existing","roles":{"graph":"[Graph1]1"},
                "style":{"theme":"slides","preserve_series":True}}],
        outputs={"project_path":str(output)})

    class RestyleController(WorkflowController):
        def open_project(self,source_path,working_copy_path):
            self.scratch=Path(working_copy_path)
            self.scratch.write_bytes(Path(source_path).read_bytes())
            return ResultEnvelope.ok({"working_copy_exists":True,"working_copy_path":working_copy_path},
                artifacts=[Artifact(working_copy_path,"origin_project")])

        def configure_graph(self,graph_name,options):
            assert graph_name=="[Graph1]1" and options["style"].preserve_series
            return self._ok("configure_graph",graph_name=graph_name,style={"theme":"slides"})

        def shutdown(self):
            if changed:
                self.scratch.write_bytes(b"manual edits")
            return self._ok("shutdown",exit_confirmed=exit_confirmed)

    controller=RestyleController()
    result=execute_spec(controller,spec)
    assert result["success"]
    assert result["styles"]["g"]["theme"]=="slides"
    assert "plot" in result["stage_ms"]
    assert controller.scratch.exists()==(changed or not exit_confirmed)
    assert bool(result["artifacts"])==controller.scratch.exists()
    assert source.read_bytes()==b"original"


def test_review_digest_and_early_blockers(tmp_path):
    source = tmp_path / "table.txt"
    source.write_text("X Y\n1 2")
    spec = minimal_spec(input={"path": str(source)}, plots=[])
    plan = compile_figure_spec(spec, origin_version="9.9")
    assert "snapshot" in str(plan["blockers"])
    source.write_text("X Y\n1 3")
    assert plan["digest"] != figure_spec_digest(spec)
    spec = minimal_spec(plots=[dict(id="a", graph_type="scatter",
                                    roles={"x":"A","y":["B","C"],"label":"D"})])
    assert "single Y" in str(compile_figure_spec(spec, origin_version="9.9")["blockers"])
