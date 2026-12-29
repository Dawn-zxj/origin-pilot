import pytest

import origin_com_automation.com.analysis as origin_api
from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.native.common import NativeValidationError, OutputRef, RangeRef
from origin_com_automation.native.operations import (
    AnalysisOperationRegistry,
    build_analysis_template_plan,
    build_get_operation_command,
    build_recalculate_operation_command,
    execute_analysis_template_plan,
    execute_xfunction_plan,
    normalize_operation_ref,
    read_analysis_operation,
    recalculate_operation,
)
from origin_com_automation.native.xfunctions import build_xfunction_plan


class NativeApp:
    Version = "10.1.0.178"

    def __init__(self):
        self.scripts = []
        self.execute_result = True
        self.lt_strings = {
            "fitlr.oy$": '[Book1]Data!(C"FitLR X",D"FitLR Y")',
        }

    def FindWorksheet(self, ref):
        return PythonSheet()

    def Execute(self, script):
        self.scripts.append(script)
        return self.execute_result

    def LTVar(self, name):
        raise AssertionError(f"unexpected LTVar read: {name}")

    def LTStr(self, name):
        return self.lt_strings.get(name, "")


class InlineWorker:
    def submit(self, fn, *, timeout=None):
        return fn()


def owned_controller(app):
    controller = OriginController(worker=InlineWorker())
    controller._app = app
    record = controller.sessions.register(
        progid="Origin.Application",
        pid=123,
        owned=True,
        visible=False,
    )
    controller._session_id = record.session_id
    controller._origin_version = app.Version
    return controller


def test_operation_refs_are_stable_and_normalized():
    ref = normalize_operation_ref("op://fitlr/abc123")
    assert ref == "op://fitlr/abc123"
    with pytest.raises(NativeValidationError, match="operation ref"):
        normalize_operation_ref('op://fitlr/a";')


def test_registry_tracks_plugin_created_operations_only():
    registry = AnalysisOperationRegistry()
    plan = build_xfunction_plan(
        "fitlr",
        {"iy": RangeRef("[Book1]Data!A:B")},
        outputs={"oy": OutputRef("[Book1]Fit!A:B")},
        create_operation=True,
        recalculate_mode="auto",
    )
    app = NativeApp()

    result = execute_xfunction_plan(app, plan, registry)

    assert result["operation_ref"] == plan.operation_ref
    operation = registry.get(plan.operation_ref)
    assert operation["xfunction"] == "fitlr"
    assert operation["recalculate_mode"] == "auto"
    assert operation["result_refs"] == {"oy": "[Book1]Fit!A:B"}


def test_dynamic_xfunction_output_is_resolved_before_operation_registration():
    registry = AnalysisOperationRegistry()
    plan = build_xfunction_plan(
        "fitlr",
        {"iy": RangeRef("[Book1]Data!(A,B)")},
        outputs={"oy": OutputRef("<new>")},
        create_operation=True,
        recalculate_mode="auto",
    )

    result = execute_xfunction_plan(NativeApp(), plan, registry)

    assert result["outputs"] == {"oy": "[Book1]Data!(C,D)"}
    operation = registry.get(plan.operation_ref)
    assert operation["operation_range"] == "[Book1]Data!(C,D)"
    assert operation["result_refs"] == {"oy": "[Book1]Data!(C,D)"}


def test_implicit_fitlr_output_is_discovered_for_operation_registration():
    registry = AnalysisOperationRegistry()
    plan = build_xfunction_plan(
        "fitlr",
        {"iy": RangeRef("[Book1]Data!(A,B)")},
        create_operation=True,
        recalculate_mode="auto",
    )

    result = execute_xfunction_plan(NativeApp(), plan, registry)

    assert result["outputs"] == {"oy": "[Book1]Data!(C,D)"}
    assert registry.get(plan.operation_ref)["operation_range"] == "[Book1]Data!(C,D)"


def test_operation_commands_reject_unsafe_ranges():
    assert build_get_operation_command("[Book1]Fit!A1") == (
        "op_change ir:=[Book1]Fit!A1 tr:=__codex_op_tree op:=get;"
    )
    assert build_recalculate_operation_command("[Book1]Fit!A1") == (
        "op_change ir:=[Book1]Fit!A1 tr:=__codex_op_tree op:=run;"
    )


def test_operation_commands_quote_worksheet_long_names():
    operation_range = "[Book1]native-defaults!(D,E)"

    assert build_get_operation_command(operation_range) == (
        'op_change ir:=[Book1]"native-defaults"!(D,E) '
        "tr:=__codex_op_tree op:=get;"
    )
    assert build_recalculate_operation_command(operation_range) == (
        'op_change ir:=[Book1]"native-defaults"!(D,E) '
        "tr:=__codex_op_tree op:=run;"
    )
    with pytest.raises(NativeValidationError, match="unsafe"):
        build_get_operation_command("[Book]1!A; del -all")


def test_read_and_recalculate_use_op_change_and_verify_state():
    app = NativeApp()
    registry = AnalysisOperationRegistry()
    registry.register(
        operation_ref="op://fitlr/abc123",
        xfunction="fitlr",
        operation_range="[Book1]Fit!A1",
        recalculate_mode="auto",
        result_refs={"oy": "[Book1]Fit!A:B"},
    )

    before = read_analysis_operation(app, "op://fitlr/abc123", registry)
    after = recalculate_operation(app, "op://fitlr/abc123", registry, wait=True)

    assert before["status"] == "available"
    assert before["native_query_confirmed"] is True
    assert after["recalculated"] is True
    assert app.scripts == [
        "op_change ir:=[Book1]Fit!A1 tr:=__codex_op_tree op:=get;",
        "op_change ir:=[Book1]Fit!A1 tr:=__codex_op_tree op:=run;",
        "op_change ir:=[Book1]Fit!A1 tr:=__codex_op_tree op:=get;",
    ]


def test_recalculation_readback_failure_is_not_reported_as_success():
    app = NativeApp()
    app.execute_result = False
    registry = AnalysisOperationRegistry()
    registry.register(
        operation_ref="op://fitlr/abc123",
        xfunction="fitlr",
        operation_range="[Book1]Fit!A1",
        recalculate_mode="manual",
        result_refs={},
    )

    with pytest.raises(NativeValidationError, match="did not confirm"):
        recalculate_operation(app, "op://fitlr/abc123", registry, wait=True)


def test_analysis_template_plans_validate_extension_and_overwrite(tmp_path):
    target = tmp_path / "analysis.ogwu"
    plan = build_analysis_template_plan(
        action="save",
        path=str(target),
        workbook_ref="[Book1]",
        overwrite=False,
    )
    assert plan.command == f'save -ik "{target.as_posix()}";'

    target.write_text("existing", encoding="utf-8")
    with pytest.raises(NativeValidationError, match="already exists"):
        build_analysis_template_plan(
            action="save",
            path=str(target),
            workbook_ref="[Book1]",
            overwrite=False,
        )
    with pytest.raises(NativeValidationError, match="extension"):
        build_analysis_template_plan(action="load", path=str(tmp_path / "bad.txt"))


def test_analysis_template_execution_checks_output_file(tmp_path):
    target = tmp_path / "analysis.ogwu"
    plan = build_analysis_template_plan(
        action="save",
        path=str(target),
        workbook_ref="[Book1]",
        overwrite=False,
    )
    app = NativeApp()

    with pytest.raises(NativeValidationError, match="was not created"):
        execute_analysis_template_plan(app, plan)


def test_controller_runs_and_lists_plugin_created_operation():
    app = NativeApp()
    controller = owned_controller(app)

    created = controller.run_xfunction(
        name="fitlr",
        parameters={"iy": RangeRef("[Book1]Data!A:B")},
        outputs={"oy": OutputRef("[Book1]Fit!A:B")},
        create_operation=True,
        recalculate_mode="auto",
    )
    listed = controller.list_analysis_operations()
    fetched = controller.get_analysis_operation(
        operation_ref=created.data["operation_ref"]
    )

    assert created.success is True
    assert listed.success is True
    assert len(listed.data["operations"]) == 1
    assert fetched.success is True
    assert fetched.data["status"] == "available"


def test_controller_recalculation_is_mutating_and_unretried():
    app = NativeApp()
    controller = owned_controller(app)
    created = controller.run_xfunction(
        name="fitlr",
        parameters={"iy": RangeRef("[Book1]Data!A:B")},
        outputs={"oy": OutputRef("[Book1]Fit!A:B")},
        create_operation=True,
        recalculate_mode="manual",
    )

    result = controller.recalculate_analysis(
        operation_ref=created.data["operation_ref"], wait=True
    )

    assert result.success is True
    assert result.data["recalculated"] is True


def test_controller_rejects_native_mutation_in_attached_session():
    app = NativeApp()
    controller = OriginController(worker=InlineWorker())
    controller._app = app
    record = controller.sessions.register(
        progid="Origin.ApplicationSI", pid=456, owned=False, visible=True
    )
    controller._session_id = record.session_id

    result = controller.run_xfunction(
        name="fitlr",
        parameters={"iy": RangeRef("[Book1]Data!A:B")},
    )

    assert result.success is False
    assert result.error_code == "ATTACHED_SESSION_PROTECTED"


def test_controller_returns_stable_validation_error_for_bad_native_request():
    controller = owned_controller(NativeApp())

    result = controller.run_xfunction(
        name="fitlr",
        parameters={"iy": "untyped range"},
    )

    assert result.success is False
    assert result.error_code == "NATIVE_VALIDATION_FAILED"


def test_controller_routes_verified_native_linear_fit_without_python_fallback():
    app = NativeApp()
    controller = owned_controller(app)

    result = controller.run_analysis(
        worksheet_name="[Book1]Data",
        method="linear_fit",
        x_column="A",
        y_column="B",
        options={
            "backend": "origin_native",
            "create_operation": True,
            "recalculate_mode": "auto",
        },
    )

    assert result.success is True
    assert result.data["backend"] == "origin_native"
    assert result.data["operation_ref"].startswith("op://fitlr/")
    assert app.scripts == [
        "fitlr -r 1 iy:=[Book1]Data!(A,B) oy:=<new>;"
    ]


def test_controller_defaults_linear_fit_to_auto_native_operation(monkeypatch):
    app = NativeApp()
    controller = owned_controller(app)
    python_calls = []
    monkeypatch.setattr(
        origin_api,
        "run_analysis_data",
        lambda *args, **kwargs: python_calls.append((args, kwargs)),
    )

    result = controller.run_analysis(
        worksheet_name="[Book1]Data",
        method="linear_fit",
        x_column="A",
        y_column="B",
    )

    assert result.success is True
    assert result.data["backend"] == "origin_native"
    assert result.data["editable_in_origin"] is True
    assert result.data["native_operation_created"] is True
    assert result.data["recalculate_mode"] == "auto"
    assert result.data["operation_ref"].startswith("op://fitlr/")
    assert app.scripts == ["fitlr -r 1 iy:=[Book1]Data!(A,B) oy:=<new>;"]
    assert python_calls == []


def test_controller_quotes_worksheet_long_name_for_native_analysis():
    app = NativeApp()
    controller = owned_controller(app)

    result = controller.run_analysis(
        worksheet_name="[Book1]native-defaults",
        method="linear_fit",
        x_column="A",
        y_column="B",
    )

    assert result.success is True
    assert app.scripts == [
        'fitlr -r 1 iy:=[Book1]"native-defaults"!(A,B) oy:=<new>;'
    ]


def test_controller_rejects_unmapped_native_analysis_method_without_python_fallback(
    monkeypatch,
):
    app = NativeApp()
    controller = owned_controller(app)
    python_calls = []
    monkeypatch.setattr(
        origin_api,
        "run_analysis_data",
        lambda *args, **kwargs: python_calls.append((args, kwargs)),
    )

    result = controller.run_analysis(
        worksheet_name="[Book1]Data",
        method="pca",
        x_column="A",
        y_column="B",
    )

    assert result.success is False
    assert result.error_code == "ORIGIN_NATIVE_METHOD_UNAVAILABLE"
    assert result.data["requested_method"] == "pca"
    assert result.data["verified_methods"] == ["fft", "linear_fit"]
    assert app.scripts == []
    assert python_calls == []


class PythonSheet:
    Cols = 2

    def FindCol(self, name, start, case_sensitive):
        return {"A": 0, "B": 1}[name]

    def GetData(self, r1, c1, r2, c2, data_format):
        return ((0.0, 1.0), (1.0, 3.0), (2.0, 5.0))


class PythonApp(NativeApp):
    def __init__(self):
        super().__init__()
        self.sheet = PythonSheet()

    def FindWorksheet(self, ref):
        return self.sheet if ref == "[Book1]Data" else None


def test_explicit_python_analysis_is_labeled_non_editable():
    result = owned_controller(PythonApp()).run_analysis(
        worksheet_name="[Book1]Data",
        method="linear_fit",
        x_column="A",
        y_column="B",
        options={"backend": "python"},
    )

    assert result.success is True
    assert result.data["backend"] == "python"
    assert result.data["editable_in_origin"] is False
    assert result.data["native_operation_created"] is False
    assert any("does not create" in warning for warning in result.warnings)


@pytest.mark.parametrize(("method", "expected"), [
    ("linear_fit", "fitlr -r 1 iy:=[Book1]Data!(A,B) oy:=<new>;"),
    ("fft", "fft1 -r 1 ix:=[Book1]Data!A iy:=[Book1]Data!B;"),
])
def test_native_numeric_columns_are_resolved_before_execution(method, expected):
    app = PythonApp()
    app.lt_strings["fft1.oy$"] = "[Book1]Data!(C,D)"
    controller = owned_controller(app)
    result = controller.run_analysis(
        worksheet_name="worksheet_page:Book1:Data", method=method, x_column=0, y_column=1
    )
    assert result.success, result.to_dict()
    assert app.scripts == [expected]
    invalid = controller.run_analysis(
        worksheet_name="[Book1]Data", method=method, x_column=0, y_column=5
    )
    assert invalid.error_code == "ANALYSIS_COLUMN_NOT_FOUND"
    assert app.scripts == [expected]


def test_repeat_fit_keeps_independent_operation_refs():
    app = PythonApp()
    controller = owned_controller(app)
    args = dict(worksheet_name="[Book1]Data", method="linear_fit", x_column=0, y_column=1)
    first = controller.run_analysis(**args)
    app.lt_strings["fitlr.oy$"] = "[Book1]Data!(E,F)"
    second = controller.run_analysis(**args)
    assert first.data["operation_ref"] != second.data["operation_ref"]
    assert controller._analysis_operations.get(first.data["operation_ref"])["operation_range"].endswith("!(C,D)")
    assert controller._analysis_operations.get(second.data["operation_ref"])["operation_range"].endswith("!(E,F)")


def test_python_failure_and_missing_pairs_do_not_poison_sta(monkeypatch):
    import threading
    from origin_com_automation.com.worker import SerialComWorker

    caller = threading.get_ident()
    app = PythonApp()
    worker = SerialComWorker(initialize=lambda: None, finalize=lambda: None)
    controller = owned_controller(app)
    controller.worker = worker
    reads = []

    def get_data(*args):
        reads.append(threading.get_ident())
        return ((0, 1), (1, None), (2, -1.23456789e-300), (3, float("nan")), (4, 9))

    def compute(method, x, y, options):
        assert threading.get_ident() == caller
        assert x == [0, 4] and y == [1, 9]
        raise RuntimeError("convergence failure")

    app.sheet.GetData = get_data
    monkeypatch.setattr(origin_api, "run_analysis_data", compute)
    try:
        failed = controller.run_analysis(
            worksheet_name="[Book1]Data", method="linear_fit", x_column=0, y_column=1,
            options={"backend": "python"},
        )
        assert failed.error_code == "ANALYSIS_EXECUTION_FAILED"
        assert failed.error_message == "convergence failure"
        assert reads and reads[0] != caller
        assert controller.list_analysis_operations().success
    finally:
        worker.stop()


def test_independent_samples_keep_unpaired_rows_and_read_two_ranges():
    app = PythonApp()
    app.sheet.Cols = 100
    calls = []

    def get_data(r1, c1, r2, c2, dtype):
        calls.append((c1, c2))
        return {0: [1, 2, 3], 99: [4, 5, 6, 1, 2]}[c1]

    app.sheet.GetData = get_data
    controller = owned_controller(app)
    args = dict(worksheet_name="[Book1]Data", x_column=0, y_column=99,
                options={"backend": "python"}, method="two_sample_ttest")
    result = controller.run_analysis(**args)
    assert calls == [(0, 0), (99, 99)]
    assert result.data["selection"]["rows_after_filter"] == 5
    assert result.data["result"]["p_value"] == pytest.approx(0.19398661790956767)
    filtered = controller.run_analysis(
        **args, filters=[{"column": "x", "operator": "gt", "value": 1}]
    )
    assert filtered.data["result"]["sample_sizes"] == [2, 5]


@pytest.mark.parametrize("method", ["descriptive_statistics", "one_sample_ttest", "fft"])
def test_single_y_ignores_missing_x_unless_x_filter(method):
    app = PythonApp()
    calls = []

    def get_data(r1, c1, r2, c2, dtype):
        calls.append((c1, c2))
        if c1 == 1:
            return [2, 10, 6]
        return [(1, 2), (None, 10), (2, 6)]

    app.sheet.GetData = get_data
    controller = owned_controller(app)
    args = dict(worksheet_name="[Book1]Data", x_column=0, y_column=1,
                options={"backend": "python", "return_row_indices": True}, method=method)
    result = controller.run_analysis(**args)
    assert result.success
    assert calls == [(1, 1)]
    assert result.data["selection"]["row_indices"] == [0, 1, 2]
    filtered = controller.run_analysis(
        **args, filters=[{"column": "x", "operator": "gt", "value": 0}]
    )
    assert filtered.success
    assert filtered.data["selection"]["row_indices"] == [0, 2]


@pytest.mark.parametrize(("stencil", "expected"), [
    ("gradient", [5, 3, 2]), ("forward", [5, 3]),
    ("backward", [3, 2]), ("central", [3])
])
def test_analysis_row_mapping_accounts_for_selection_and_stencil(stencil, expected):
    app = PythonApp()
    app.sheet.GetData = lambda *args: [(1, 1), (2, 4), (3, None), (4, 16)]
    result = owned_controller(app).run_analysis(
        worksheet_name="[Book1]Data", x_column=0, y_column=1, method="derivative",
        options={"backend": "python", "return_row_indices": True, "derivative_method": stencil},
        row_start=2, row_order="reverse",
    )
    assert result.success
    assert result.data["selection"]["row_indices"] == expected
