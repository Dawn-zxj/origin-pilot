"""Strict declarative figure specifications and preflight compilation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from ..com.versions import _origin_version_at_least
from ..graphs.catalog import GraphCatalogError, validate_graph_request
from ..graphs.style import GraphStyle
from ..mcp.schemas import AnalysisExecution
from ..native.xfunctions import verified_native_analysis_methods
from ..services.analysis import build_analysis_request
from ..services.exports import export_suffixes
from ..utils.hashing import canonical_digest, sha256_file
from ..utils.runtime import StrictModel


class FigureInput(StrictModel):
    path: str
    worksheet_ref: str | None = None
    sheet_name: str | None = None
    has_header: bool | None = None
    source_mode: Literal["linked", "snapshot"] = "linked"


COLUMN_RESULTS = {
    "smooth": "smoothed",
    "derivative": "derivative",
    "normalization": "normalized",
    "linear_fit": "fitted",
    "polynomial_fit": "fitted",
    "nonlinear_fit": "fitted",
    "peak_analysis": "y",
}


class FigureAnalysis(AnalysisExecution):
    output_column: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Append aligned Python results under this new long name. Reference by name in later steps.",
    )
    id: str
    method: str
    worksheet_ref: str
    x_column: str | int
    y_column: str | int
    options: dict[str, Any] = Field(default_factory=dict)
    # Keep the v1 FigureSpec enum order stable for clients pinning the MCP schema.
    backend: Literal["origin_native", "python"] = "origin_native"
    row_start: int = 0
    row_end: int = -1

    @property
    def stage(self) -> str:
        if self.backend == "python":
            return "analysis"
        return "native_operation" if self.create_operation else "native_analysis"

    @model_validator(mode="after")
    def execution_modes_are_explicit(self) -> "FigureAnalysis":
        if self.output_column is not None:
            self.output_column = self.output_column.strip()
            if not self.output_column or self.output_column.isdecimal():
                raise ValueError("output_column must be a nonnumeric label")
            if self.backend != "python" or self.method not in COLUMN_RESULTS:
                raise ValueError("output_column requires row-aligned Python analysis")
        reserved = sorted(set(self.options) & {"backend", "create_operation", "recalculate_mode"})
        if reserved:
            raise ValueError(
                "analysis options contain reserved execution fields: " + ", ".join(reserved)
            )
        if (
            self.backend == "origin_native"
            and not self.create_operation
            and self.recalculate_mode != "none"
        ):
            raise ValueError("recalculate_mode must be none when create_operation is false")
        return self


class FigurePlot(StrictModel):
    style: GraphStyle | None = None
    id: str
    graph_type: str
    roles: dict[str, str | int | list[str | int]]
    graph_name: str | None = None
    allow_unverified: bool = False


class FigureExport(StrictModel):
    repair_text_overlines: bool | None = None
    graph_id: str
    path: str
    format: Literal["png", "tiff", "pdf", "svg"]


class FigureOutputs(StrictModel):
    project_path: str
    overwrite: Literal["error", "replace"] = "error"
    exports: list[FigureExport] = Field(default_factory=list)


class FigureQA(StrictModel):
    critical_columns: list[str] = Field(default_factory=list)
    minimum_rows: int = Field(default=1, ge=1)
    expected_colors: list[str] = Field(default_factory=list)
    reopen_project: bool = False


class FigureSpec(StrictModel):
    schema_version: Literal[1] = 1
    route: Literal["data_to_project", "restyle_project"]
    input: FigureInput
    analyses: list[FigureAnalysis] = Field(default_factory=list)
    plots: list[FigurePlot] = Field(default_factory=list)
    outputs: FigureOutputs
    qa: FigureQA = Field(default_factory=FigureQA)
    visible: bool = False

    @model_validator(mode="after")
    def unique_ids(self) -> "FigureSpec":
        analysis_ids = [item.id for item in self.analyses]
        plot_ids = [item.id for item in self.plots]
        if len(analysis_ids) != len(set(analysis_ids)):
            raise ValueError("analysis ids must be unique")
        if len(plot_ids) != len(set(plot_ids)):
            raise ValueError("plot ids must be unique")
        return self


def figure_spec_digest(spec: FigureSpec) -> str:
    source = Path(spec.input.path).expanduser().resolve()
    return canonical_digest(
        {
            "spec": spec.model_dump(mode="json", exclude_none=True),
            "input_sha256": sha256_file(source) if source.is_file() else None,
        }
    )


def _check_operations(
    spec: FigureSpec,
    resolved_input_worksheet_ref: str | None,
    blockers: list[str],
    warnings: list[str],
) -> dict[str, str]:
    def check_ref(label: str, reference: Any) -> None:
        if resolved_input_worksheet_ref and reference != resolved_input_worksheet_ref:
            blockers.append(
                f"snapshot input will create {resolved_input_worksheet_ref}, "
                f"but {label} references {reference}"
            )

    for analysis in spec.analyses:
        check_ref(f"analysis {analysis.id}", analysis.worksheet_ref)
        try:
            build_analysis_request(
                method=analysis.method,
                x_column=str(analysis.x_column),
                y_column=str(analysis.y_column),
                options=analysis.options,
            )
        except ValueError as exc:
            blockers.append(f"analysis {analysis.id}: {exc}")
        if (
            analysis.row_start < 0
            or analysis.row_end != -1
            and analysis.row_end < analysis.row_start
        ):
            blockers.append(f"analysis {analysis.id} has an invalid row range")
        if analysis.backend == "origin_native":
            if analysis.method not in verified_native_analysis_methods():
                blockers.append(
                    f"analysis {analysis.id} has no native mapping for {analysis.method}"
                )
            if analysis.method == "fft" and analysis.options.get("sample_spacing", 1) != 1:
                blockers.append("native FFT requires unit sample spacing")
            if (analysis.row_start, analysis.row_end) != (0, -1):
                blockers.append(f"native analysis {analysis.id} requires full columns")

    plot_capabilities: dict[str, str] = {}
    for plot in spec.plots:
        if plot.graph_type == "existing":
            if (
                spec.route != "restyle_project"
                or set(plot.roles) != {"graph"}
                or not isinstance(plot.roles.get("graph"), str)
                or not str(plot.roles["graph"]).strip()
                or plot.graph_name
            ):
                blockers.append(
                    f"plot {plot.id}: existing requires restyle_project and only a graph role"
                )
            plot_capabilities[plot.id] = "existing"
            continue
        try:
            entry = validate_graph_request(plot.graph_type, plot.roles)
        except GraphCatalogError as exc:
            blockers.append(f"plot {plot.id}: {exc}")
            continue
        plot_capabilities[plot.id] = entry["status"]
        if plot.style:
            if entry["status"] != "verified":
                blockers.append(f"plot {plot.id}: style requires a verified XY graph")
            try:
                ys = plot.roles.get("y")
                plot.style.check_count(len(ys) if isinstance(ys, list) else 1)
            except ValueError as exc:
                blockers.append(f"plot {plot.id}: {exc}")
        if entry["input_kind"] == "worksheet":
            reference = plot.roles.get("worksheet")
            if reference is not None:
                check_ref(f"plot {plot.id}", reference)
            elif (
                spec.route == "restyle_project"
                and not spec.input.worksheet_ref
                and (
                    entry["status"] == "verified"
                    or plot.graph_type in {"box", "violin", "histogram", "errorbar"}
                )
            ):
                blockers.append(f"plot {plot.id} requires a worksheet role")
        if entry["status"] == "supported_unverified":
            if entry["plot_id"] is None:
                blockers.append(
                    f"plot {plot.id} has no enabled Origin mapping for {plot.graph_type}"
                )
            elif not plot.allow_unverified:
                blockers.append(
                    f"plot {plot.id} is supported-unverified and requires explicit allow_unverified"
                )
            else:
                warnings.append(f"plot {plot.id} uses a supported-unverified graph route")

    return plot_capabilities


def _check_exports(
    spec: FigureSpec,
    origin_version: str | None,
    source: Path,
    output: Path,
    blockers: list[str],
) -> list[str]:
    plot_ids = {plot.id for plot in spec.plots}
    exports: list[str] = []
    seen_paths = {source, output}
    for export in spec.outputs.exports:
        path = Path(export.path).expanduser().resolve()
        if export.repair_text_overlines and export.format != "svg":
            blockers.append("repair_text_overlines requires SVG")
        if export.graph_id not in plot_ids:
            blockers.append(f"export references unknown graph id: {export.graph_id}")
        if path.suffix.lower() not in export_suffixes(export.format):
            blockers.append(f"export path does not match {export.format}: {path}")
        if (
            export.format == "svg"
            and origin_version
            and not _origin_version_at_least(origin_version, (9, 85))
        ):
            blockers.append(f"SVG export is unavailable on Origin {origin_version}")
        if path.exists() and spec.outputs.overwrite == "error":
            blockers.append(f"export already exists: {path}")
        if path in seen_paths:
            blockers.append(f"export path collision: {path}")
        seen_paths.add(path)
        exports.append(str(path))
    for column in spec.qa.critical_columns:
        if not re.fullmatch(r"[A-Za-z]+|[0-9]+", column.strip()):
            blockers.append(f"critical column must use letters or a zero-based index: {column}")
    if spec.qa.expected_colors:
        if not any(export.format == "png" for export in spec.outputs.exports):
            blockers.append("expected_colors requires at least one PNG export")
        if any(not re.fullmatch(r"#?[0-9a-fA-F]{6}", color) for color in spec.qa.expected_colors):
            blockers.append("expected_colors must contain six-digit RGB hex values")
    return exports


def _stages(spec: FigureSpec) -> list[dict[str, Any]]:
    input_stage = (
        "connector"
        if spec.route == "data_to_project" and spec.input.source_mode == "linked"
        else "input"
    )
    stages = [
        {"id": "preflight", "mutation": False},
        {"id": "start", "mutation": True},
        {"id": input_stage, "mutation": True},
    ]
    for stage in dict.fromkeys(item.stage for item in spec.analyses):
        stages.append({"id": stage, "mutation": True})
    if any(a.output_column for a in spec.analyses):
        stages.append({"id": "analysis_output", "mutation": True})
    if spec.plots:
        stages.append({"id": "plot", "mutation": True})
    stages.extend(
        [
            {"id": "save", "mutation": True},
            *([{"id": "export", "mutation": True}] if spec.outputs.exports else []),
            *([{"id": "reopen", "mutation": True}] if spec.qa.reopen_project else []),
            {"id": "qa", "mutation": False},
            {"id": "shutdown", "mutation": True},
        ]
    )
    return stages


def compile_figure_spec(
    spec: FigureSpec,
    *,
    origin_version: str | None,
) -> dict[str, Any]:
    blockers: list[str] = []
    warnings: list[str] = []
    source = Path(spec.input.path).expanduser().resolve()
    if not source.is_file():
        blockers.append(f"input does not exist: {source}")
    if spec.route == "data_to_project" and source.suffix.lower() not in {
        ".csv",
        ".tsv",
        ".txt",
        ".xls",
        ".xlsx",
        ".xlsm",
    }:
        blockers.append("data_to_project requires CSV, TSV, or Excel input")
    if (
        spec.route == "data_to_project"
        and source.suffix.lower() == ".txt"
        and spec.input.source_mode == "linked"
    ):
        blockers.append("TXT requires input.source_mode=snapshot and a bare worksheet_ref")
    if spec.route == "restyle_project" and source.suffix.lower() != ".opju":
        blockers.append("restyle_project requires an OPJU input")
    output = Path(spec.outputs.project_path).expanduser().resolve()
    if output.suffix.lower() != ".opju":
        blockers.append("project output must use .opju")
    if output.exists() and spec.outputs.overwrite == "error":
        blockers.append(f"project output already exists: {output}")
    if source == output:
        blockers.append("project output must not overwrite the input")
    # A new workbook and the worksheet created in it have different identifiers.
    # A linked connector can rename the sheet, so bind its alias after import.
    requested = (spec.input.worksheet_ref or "").strip()
    book = requested or source.stem
    resolved_input_worksheet_ref = None
    is_data = spec.route == "data_to_project"
    if is_data and spec.input.source_mode == "snapshot":
        if not requested or any(token in requested for token in "[]!"):
            blockers.append("snapshot input.worksheet_ref must be a bare workbook name")
        else:
            resolved_input_worksheet_ref = f"[{book}]Sheet1"
    elif is_data:
        match = re.fullmatch(r"\[([^\]]+)\](.+)", requested)
        if match:
            book = match[1]
    elif not requested and (spec.qa.critical_columns or spec.qa.minimum_rows > 1):
        blockers.append("worksheet QA requires input.worksheet_ref for restyle_project")

    plot_capabilities = _check_operations(spec, resolved_input_worksheet_ref, blockers, warnings)
    exports = _check_exports(spec, origin_version, source, output, blockers)
    return {
        "schema_version": 1,
        "digest": figure_spec_digest(spec),
        "route": spec.route,
        "origin_version": origin_version,
        "executor_executable": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "stages": _stages(spec),
        "plot_capabilities": plot_capabilities,
        "styles": {p.id: p.style.model_dump(exclude_none=True) for p in spec.plots if p.style},
        "execution_modes": {
            "source_mode": spec.input.source_mode,
            "analysis_backends": sorted({item.backend for item in spec.analyses}),
            "native_operation_count": sum(
                item.backend == "origin_native" and item.create_operation for item in spec.analyses
            ),
        },
        "resolved_input": str(source),
        "resolved_workbook": book if is_data else None,
        "resolved_exports": exports,
        "resolved_input_worksheet_ref": resolved_input_worksheet_ref,
        "resolved_project_output": str(output),
    }
