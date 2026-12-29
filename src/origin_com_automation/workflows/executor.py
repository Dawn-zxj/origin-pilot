"""Execute each FigureSpec as a single owned Origin session."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any, Callable

from ..com.worksheet_support import is_missing_cell
from ..contracts import ResultEnvelope
from ..graphs.preview import inspect_png
from ..native.formulas import column_index
from ..utils.runtime import controller_origin_version
from .figurespec import FigureSpec, compile_figure_spec


class FigureExecutionError(RuntimeError):
    code = "FIGURE_EXECUTION_FAILED"


class _StageFailure(Exception):
    def __init__(self, code: str, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


def _check_rows(values: list[list[Any]], spec: FigureSpec) -> dict[str, Any]:
    rows = [row for row in values if any(not is_missing_cell(value) for value in row)]
    qa = {"rows": len(rows), "minimum_rows": spec.qa.minimum_rows}
    if len(rows) < spec.qa.minimum_rows:
        raise _StageFailure("FIGURE_QA_FAILED", "Not enough populated worksheet rows", qa)
    for column in spec.qa.critical_columns:
        key = column.strip().upper()
        index = int(key) if key.isdecimal() else column_index(key)
        if not any(index < len(row) and not is_missing_cell(row[index]) for row in rows):
            raise _StageFailure("FIGURE_QA_FAILED", f"Missing or empty column: {column}", qa)
    return qa


def _check_colors(paths: list[str], colors: list[str]) -> dict[str, int]:
    counts = dict.fromkeys(colors, 0)
    for path in paths:
        pixels = inspect_png(path, expected_colors=colors)["expected_color_pixels"]
        for color in counts:
            counts[color] += pixels[color]
    if not all(counts.values()):
        raise _StageFailure("FIGURE_QA_FAILED", "Expected colors missing from PNG exports", counts)
    return counts


def execute_figure(
    controller: Any,
    spec: FigureSpec,
    *,
    expected_digest: str,
    context: Any,
) -> dict[str, Any]:
    # Keep interactive tools from interleaving with a background figure's project.
    with getattr(controller, "operation_lock", nullcontext()):
        context.stage("preflight", mutation=False)
        plan = compile_figure_spec(spec, origin_version=controller_origin_version(controller))
        if plan["digest"] != expected_digest:
            raise FigureExecutionError("FigureSpec digest does not match the approved plan")
        if not plan["executor_executable"]:
            raise FigureExecutionError("; ".join(plan["blockers"]))
        return _FigureRun(controller, spec, context, plan).execute()


class _FigureRun:
    """State for one execution. Keep partial results when a later stage fails."""

    def __init__(self, controller: Any, spec: FigureSpec, context: Any, plan: dict[str, Any]):
        self.controller = controller
        self.spec = spec
        self.context = context
        self.plan = plan
        self.stage = "preflight"
        self.completed = ["preflight"]
        self.graphs: dict[str, str] = {}
        self.outcome: dict[str, Any] = {
            "success": False,
            "digest": plan["digest"],
            "route": spec.route,
            "completed_stages": self.completed,
            "artifacts": [],
            "warnings": list(plan["warnings"]),
            "graph_names": self.graphs,
            "analyses": {},
        }

    def execute(self) -> dict[str, Any]:
        started = False
        try:
            session = self.run(
                "start", self.controller.start, visible=self.spec.visible, attach=False
            )
            if session.get("already_active") or session.get("owned") is False:
                raise _StageFailure(
                    "SESSION_ALREADY_ACTIVE", "FigureSpec requires a fresh owned session"
                )
            started = True
            worksheet = self.load_input()
            self.outcome["resolved_worksheet_ref"] = worksheet or None
            self.analyze_and_plot(worksheet)
            png_paths = self.save_outputs()
            self.outcome["qa"] = self.verify(worksheet, png_paths)
            self.outcome["success"] = True
        except Exception as exc:
            self.record_failure(exc)
        finally:
            if started:
                try:
                    self.run("shutdown", self.controller.shutdown)
                except Exception as exc:
                    self.record_failure(exc)
        return self.outcome

    def run(
        self, name: str, method: Callable[..., ResultEnvelope], /, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        self.stage = name
        self.context.stage(name, mutation=name != "qa")
        result = method(*args, **kwargs)
        self.outcome["artifacts"].extend(item.to_dict() for item in result.artifacts)
        self.outcome["warnings"].extend(result.warnings)
        if not result.success:
            raise _StageFailure(
                result.error_code or "FIGURE_EXECUTION_FAILED",
                result.error_message or f"{name} failed",
                result.data,
            )
        if name not in self.completed:
            self.completed.append(name)
        return result.data or {}

    def record_failure(self, exc: Exception) -> None:
        if self.stage in self.completed:
            self.completed.remove(self.stage)
        error = {
            "failed_stage": self.stage,
            "error_code": getattr(exc, "code", "FIGURE_EXECUTION_FAILED"),
            "error_message": str(exc),
            "data": getattr(exc, "data", None),
        }
        if "failed_stage" in self.outcome:
            self.outcome["shutdown_error"] = error
        else:
            self.outcome.update(error, success=False)

    def load_input(self) -> str:
        source = self.spec.input
        requested = (source.worksheet_ref or "").strip()
        if self.spec.route == "restyle_project":
            self.run("input", self.controller.open_project, source_path=self.plan["resolved_input"])
            return requested
        imported = self.run(
            "connector" if source.source_mode == "linked" else "input",
            self.controller.import_data,
            file_path=self.plan["resolved_input"],
            worksheet_name=self.plan["resolved_workbook"],
            sheet_name=source.sheet_name,
            has_header=source.has_header,
            target_mode="new_workbook",
            source_mode=source.source_mode,
        )
        worksheet = str(imported.get("worksheet_ref") or "").strip()
        planned = self.plan["resolved_input_worksheet_ref"]
        if not worksheet and (planned or not requested):
            raise _StageFailure(
                "FIGURE_INPUT_REF_UNCONFIRMED", "Import did not return worksheet_ref", imported
            )
        if planned and worksheet != planned:
            raise _StageFailure(
                "FIGURE_INPUT_REF_MISMATCH",
                f"Origin created {worksheet}, expected {planned}",
                {"actual_worksheet_ref": worksheet, "planned_worksheet_ref": planned},
            )
        return worksheet or requested

    def analyze_and_plot(self, worksheet: str) -> None:
        def resolve(reference: Any) -> Any:
            aliases = (None, self.spec.input.worksheet_ref, self.plan["resolved_workbook"])
            return worksheet if reference in aliases else reference

        for analysis in self.spec.analyses:
            self.outcome["analyses"][analysis.id] = self.run(
                analysis.stage,
                self.controller.run_analysis,
                worksheet_name=resolve(analysis.worksheet_ref),
                method=analysis.method,
                x_column=analysis.x_column,
                y_column=analysis.y_column,
                options={
                    **analysis.options,
                    "backend": analysis.backend,
                    "create_operation": analysis.create_operation,
                    "recalculate_mode": analysis.recalculate_mode,
                },
                row_start=analysis.row_start,
                row_end=analysis.row_end,
            )
        for plot in self.spec.plots:
            roles = dict(plot.roles)
            if "worksheet" in roles or self.plan["plot_capabilities"][plot.id] == "verified":
                roles["worksheet"] = resolve(roles.get("worksheet"))
            graph = self.run(
                "plot",
                self.controller.create_graph,
                graph_type=plot.graph_type,
                roles=roles,
                graph_name=plot.graph_name,
                allow_unverified=plot.allow_unverified,
            )
            graph_name = graph.get("graph_name") or graph.get("graph_id") or plot.graph_name
            if not graph_name and any(
                export.graph_id == plot.id for export in self.spec.outputs.exports
            ):
                raise _StageFailure(
                    "FIGURE_GRAPH_REF_UNCONFIRMED", f"No Origin graph ref for {plot.id}"
                )
            self.graphs[plot.id] = graph_name or plot.id

    def save_outputs(self) -> list[str]:
        outputs = self.spec.outputs
        replace = outputs.overwrite == "replace"
        self.run(
            "save",
            self.controller.save_project_copy,
            target_path=self.plan["resolved_project_output"],
            overwrite=replace,
        )
        png_paths = []
        for export, path in zip(outputs.exports, self.plan["resolved_exports"], strict=True):
            exported = self.run(
                "export",
                self.controller.export_graph,
                graph_name=self.graphs[export.graph_id],
                output_path=path,
                export_format=export.format,
                overwrite="replace" if replace else "skip",
            )
            if export.format == "png":
                png_paths.append(exported.get("path") or path)
        return png_paths

    def verify(self, worksheet: str, png_paths: list[str]) -> dict[str, Any]:
        if self.spec.qa.reopen_project:
            self.run(
                "reopen",
                self.controller.open_project,
                source_path=self.plan["resolved_project_output"],
            )
        qa: dict[str, Any] = {}
        if worksheet:
            table = self.run("qa", self.controller.read_worksheet, worksheet, data_format="variant")
            qa.update(_check_rows(table.get("values", []), self.spec))
        else:
            self.stage = "qa"
            self.context.stage("qa", mutation=False)
            self.completed.append("qa")
        if self.spec.qa.expected_colors:
            qa["expected_color_pixels"] = _check_colors(png_paths, self.spec.qa.expected_colors)
        return qa
