"""Graph creation, layout, plotting and export."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..contracts import Artifact, ResultEnvelope
from ..graphs.catalog import GraphCatalogError, validate_graph_request
from ..graphs.layout import GraphLayoutError, build_layout_plan
from ..graphs.preview import inspect_png
from ..graphs.style import GraphStyle
from .graph_style import apply_style, prepare_style
from ..graphs.templates import GraphTemplateError, apply_template_plan, installed_template
from ..native.common import NativeValidationError, RangeRef, labtalk_range
from ..native.formulas import column_letters
from ..objects.validation import ObjectPlanError
from ..services.exports import (
    export_suffixes,
    normalize_export_format,
    publish_export,
    validate_export_path,
)
from ..services.graphs import build_graph_spec
from ..services.svg_text import format_svg_text
from ..services.watermarks import inspect_export_watermark
from .constants import (
    ORIGIN_CREATE_HIDDEN,
    ORIGIN_PAGE_GRAPH,
    ORIGIN_PLOT_COLUMN,
    ORIGIN_PLOT_LINE,
    ORIGIN_PLOT_LINESYMB,
    ORIGIN_PLOT_SCATTER,
)
from .errors import (
    LabTalkExecutionError,
)
from .graph_data import (
    _categorical_legend_commands,
    _categorical_style_commands,
    _data_plot_label_commands,
    _execute_graph_commands,
    _origin_data_reference,
    _verify_categorical_legend,
)
from .graph_layout import execute_layout
from .graph_support import (
    DATA_BINDING_PLOT_TYPES,
    SCALE_TYPES,
    graph_configuration_commands as _graph_configuration_commands,
    graph_page_name as _graph_page_name,
    normalize_categorical_legend,
    normalize_categorical_style,
    normalize_graph_data_binding,
    resolve_graph_layer as _resolve_graph_layer,
)
from .project_support import (
    collection_items as _collection_items,
    labtalk_quote as _labtalk_quote,
    safe_attr as _safe_attr,
    safe_call as _safe_call,
    same_origin_object as _same_origin_object,
)
from .runtime import OriginRuntime, _owned_operation, _serialized_operation
from .versions import _origin_version_at_least
from .worksheet_io import _column_index, _resolve_worksheet, _worksheet_column
from .worksheet_support import worksheet_reference


def _add_xy_plot(app: Any, layer: Any, sheet: Any, x: int, y: int, plot_type: int) -> Any:
    """Bind one explicit XY pair per DataPlot, including multi-series layers."""
    data_range = app.NewDataRange()
    data_range.Add("X", sheet, 0, x, -1, x)
    data_range.Add("Y", sheet, 0, y, -1, y)
    plot = layer.DataPlots.Add(data_range, plot_type)
    if plot is None:
        raise OSError("Origin did not create the data plot")
    return plot


class GraphOperations(OriginRuntime):
    @_serialized_operation
    def create_graph(
        self,
        *,
        graph_type: str,
        roles: Mapping[str, Any],
        graph_name: str | None = None,
        allow_unverified: bool = False,
        style: GraphStyle | None = None,
    ) -> ResultEnvelope:
        try:
            catalog_entry = validate_graph_request(graph_type, roles)
        except GraphCatalogError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))
        if graph_type in {"box", "violin", "histogram", "errorbar"} and not roles.get("worksheet"):
            return ResultEnvelope.fail(
                "GRAPH_WORKSHEET_REQUIRED", "This graph requires a worksheet"
            )
        if catalog_entry["status"] == "verified":
            if not roles.get("worksheet"):
                return ResultEnvelope.fail(
                    "GRAPH_WORKSHEET_REQUIRED",
                    "Verified worksheet graphs require the worksheet role",
                )
            y_value = roles["y"]
            y_columns = list(y_value) if isinstance(y_value, (list, tuple)) else [y_value]
            return self.create_plot(
                worksheet_name=str(roles.get("worksheet", "")),
                graph_type=graph_type,
                x_column=roles["x"],
                y_columns=y_columns,
                label_column=roles.get("label"),
                graph_name=graph_name,
                **({"options": {"style": style}} if style else {}),
            )
        if style:
            return ResultEnvelope.fail(
                "INVALID_GRAPH_OPTIONS", "Style requires a verified worksheet graph"
            )
        if not allow_unverified:
            return ResultEnvelope.fail(
                "GRAPH_TYPE_UNVERIFIED",
                f"{graph_type} is supported-unverified; set allow_unverified explicitly",
                data={"catalog": catalog_entry},
            )
        guard = self._guard_mutation()
        if guard:
            return guard
        try:
            serialized_roles = {
                key: [RangeRef(str(v)).value for v in value]
                if isinstance(value, (list, tuple))
                else RangeRef(str(value)).value
                for key, value in roles.items()
            }
        except NativeValidationError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))
        plot_id = catalog_entry["plot_id"]
        if plot_id is None:
            return ResultEnvelope.fail(
                "GRAPH_EXECUTION_MAPPING_UNVERIFIED",
                f"No numeric Origin plot mapping is enabled for {graph_type}",
                data={"catalog": catalog_entry},
            )

        def execute(retry_error: bool = True) -> ResultEnvelope:
            app = self._require_app()
            pairs: list[str] = []
            if catalog_entry["input_kind"] == "matrix":
                command = f"plotm im:={serialized_roles['z']}"
            else:
                keys = catalog_entry["required_roles"]
                if worksheet := serialized_roles.get("worksheet"):
                    ref = worksheet_reference(worksheet)
                    sheet = _resolve_worksheet(app, ref)
                    if graph_type in {"box", "violin", "histogram", "errorbar"}:
                        # Some Origin releases silently skip plotxy when a graph is active.
                        sheet.Parent.Show = 1
                        if not app.Execute(
                            f"win -a {sheet.Parent.Name};page.active={int(sheet.Index) + 1};"
                        ):
                            return ResultEnvelope.fail(
                                "GRAPH_SOURCE_INACTIVE", "Cannot activate source"
                            )
                    if graph_type == "errorbar":
                        # An explicit graph template can turn the third column into a second Y.
                        source = (
                            "("
                            + ",".join(str(_column_index(sheet, roles[k]) + 1) for k in keys)
                            + ")"
                        )
                    elif graph_type in {"box", "violin", "histogram"}:
                        ys = roles["y"] if isinstance(roles["y"], (list, tuple)) else [roles["y"]]
                        pairs = [f"(#,{_column_index(sheet, y) + 1})" for y in ys]
                        rhs = pairs[0] if len(pairs) == 1 else "(" + ",".join(pairs) + ")"
                        source = labtalk_range(f"[{sheet.Parent.Name}]{sheet.Name}!{rhs}")
                    else:
                        columns = [column_letters(_column_index(sheet, roles[key])) for key in keys]
                        source = labtalk_range(f"{ref}!({','.join(columns)})")
                else:
                    source = "(" + ",".join(serialized_roles[key] for key in keys) + ")"
                function = "plotxyz iz" if graph_type in {"scatter_3d", "ternary"} else "plotxy iy"
                command = f"{function}:={source}"

            template = catalog_entry["template"]
            if graph_type in {"violin", "heatmap"}:
                program = _safe_call(app, "Path", 4)
                if program:
                    installed = installed_template(Path(str(program)), graph_type, template)
                    if installed:
                        template = installed
                    elif graph_type == "violin":
                        # Missing Violin.otpu can silently produce a regular box plot (also 206).
                        return ResultEnvelope.fail(
                            "GRAPH_TEMPLATE_UNAVAILABLE",
                            "Violin template unavailable. Use box or install the Origin violin template.",
                        )
            name = (
                f" name:={graph_name}"
                if graph_name and re.fullmatch(r"[A-Za-z]\w*", graph_name)
                else ""
            )
            if graph_type == "errorbar":
                command += " plot:=201;"
            else:
                command += f" plot:={plot_id} ogl:=<new template:={template}{name}>;"
            previous = {page.Name for page in _collection_items(app.GraphPages)}
            accepted = app.Execute(command)
            if accepted in (False, 0):
                return ResultEnvelope.fail(
                    "GRAPH_CREATE_REJECTED", f"Origin rejected {graph_type} creation"
                )
            created = [
                page for page in _collection_items(app.GraphPages) if page.Name not in previous
            ]
            if len(created) != 1 or not any(
                _safe_attr(layer.DataPlots, "Count")
                for layer in _collection_items(created[0].Layers)
            ):
                return ResultEnvelope.fail(
                    "GRAPH_CREATE_UNCONFIRMED",
                    "Origin accepted the command but a new populated graph was not confirmed",
                    data={"created_graph_refs": [page.Name for page in created]},
                )
            actual_name = str(created[0].Name)
            if graph_type == "errorbar":
                layer = app.FindGraphLayer(actual_name)
                if layer is None or int(layer.DataPlots.Count) != 2:
                    return ResultEnvelope.fail("GRAPH_CREATE_UNCONFIRMED", "Missing error series")
                error_dataset = _origin_data_reference(layer.DataPlots.Item(1))
                if not error_dataset or not re.fullmatch(r"[\w.]+", error_dataset):
                    return ResultEnvelope.fail("GRAPH_CREATE_UNCONFIRMED", "Missing error dataset")
                variable = "cx" + uuid4().hex[:8]
                try:
                    ok = layer.Execute(f"get {error_dataset} -pt {variable};")
                    kind = app.LTVar(variable) if ok else None
                finally:
                    layer.Execute(f"del -v {variable};")
                if kind == 200 and retry_error:
                    # Origin 10.1 can reuse a prior line style on the first XY plot after
                    # a histogram. Discard only this call's newly created incorrect graph.
                    if re.fullmatch(r"[A-Za-z]\w*", actual_name) and app.Execute(
                        f"win -cd {actual_name};"
                    ):
                        return execute(retry_error=False)
                if kind != 231:
                    return ResultEnvelope.fail(
                        "GRAPH_CREATE_UNCONFIRMED",
                        "Origin did not bind Y errors",
                        data={"plot_type": kind, "command": command, "dataset": error_dataset},
                    )
                _execute_graph_commands(layer, ["label -r legend;"], "Error plot styling failed")
            if graph_type in {"box", "violin", "histogram"} and serialized_roles.get("worksheet"):
                layer = app.FindGraphLayer(actual_name)
                if layer is None or int(layer.DataPlots.Count) < len(pairs):
                    return ResultEnvelope.fail(
                        "GRAPH_CREATE_UNCONFIRMED", "Missing distribution groups"
                    )
                colors = GraphStyle().colors()
                commands = ["layer -gu;label -r legend;" if len(pairs) > 1 else "label -r legend;"]
                commands.extend(
                    f'set %({i + 1},@D) -pfb color("{colors[i % len(colors)]}");'
                    for i in range(len(pairs))
                )
                _execute_graph_commands(layer, commands, "Distribution style failed")
            if graph_name and actual_name != graph_name:
                created[0].LongName = graph_name
            return ResultEnvelope.ok(
                {
                    "graph_type": graph_type,
                    "graph_name": actual_name,
                    "graph_id": f"[{actual_name}]1",
                    "roles": serialized_roles,
                    "status": "supported_unverified",
                    "origin_command_accepted": True,
                },
                warnings=[
                    "The graph exists with plots. Check the requested style and data bindings."
                ],
            )

        return self._submit(execute, stage=f"create_graph_{graph_type}")

    @_owned_operation
    def manage_graph_layout(
        self,
        *,
        action: str,
        graph_ref: str,
        source_graph_refs: list[str] | None = None,
        layer_refs: list[str] | None = None,
        position: list[float] | None = None,
        rows: int | None = None,
        columns: int | None = None,
    ) -> ResultEnvelope:
        try:
            plan = build_layout_plan(
                action=action,
                graph_ref=graph_ref,
                source_graph_refs=source_graph_refs,
                layer_refs=layer_refs,
                position=position,
                rows=rows,
                columns=columns,
            )
        except (GraphLayoutError, ObjectPlanError) as exc:
            return ResultEnvelope.fail(getattr(exc, "code", "GRAPH_LAYOUT_INVALID"), str(exc))

        return self._submit(
            lambda: execute_layout(self._require_app(), plan),
            stage=f"graph_layout_{plan.action}",
        )

    @_owned_operation
    def apply_graph_template(
        self,
        *,
        graph_ref: str,
        template_path: str,
        expected_sha256: str,
        required_layers: int | None = None,
    ) -> ResultEnvelope:
        def execute() -> ResultEnvelope:
            app = self._require_app()
            page = _safe_call(_safe_attr(app, "GraphPages"), "Item", _graph_page_name(graph_ref))
            if page is None:
                return ResultEnvelope.fail("GRAPH_NOT_FOUND", f"Graph not found: {graph_ref}")
            layers = _safe_attr(page, "Layers")
            actual_layers = int(_safe_attr(layers, "Count", 0) or 0)
            try:
                plan = apply_template_plan(
                    graph_ref=graph_ref,
                    template_path=template_path,
                    expected_sha256=expected_sha256,
                    required_layers=required_layers,
                    actual_layers=actual_layers,
                )
            except (GraphTemplateError, ObjectPlanError) as exc:
                return ResultEnvelope.fail(getattr(exc, "code", "GRAPH_TEMPLATE_INVALID"), str(exc))
            return ResultEnvelope.fail(
                "GRAPH_TEMPLATE_UNSUPPORTED_ON_VERSION",
                "Applying an OTP to an existing graph has no verified non-destructive adapter for this Origin version",
                data={
                    "graph_ref": graph_ref,
                    "template_path": str(plan.template_path),
                    "sha256": plan.sha256,
                    "layers": actual_layers,
                    "detected_origin": str(_safe_attr(app, "Version", self._origin_version or ""))
                    or None,
                    "command_executed": False,
                    "reason": (
                        "template_apply is not an Origin X-Function and LoadTemplate "
                        "may replace layers/data bindings"
                    ),
                },
            )

        return self._submit(execute, stage="apply_graph_template")

    @_serialized_operation
    def view_graph(
        self,
        *,
        graph_name: str,
        output_path: str | None = None,
        expected_colors: list[str] | None = None,
        tolerance: int = 12,
    ) -> ResultEnvelope:
        target = (
            Path(output_path).expanduser().resolve()
            if output_path
            else (Path(tempfile.gettempdir()) / f"origin-preview-{uuid4().hex}.png")
        )
        exported = self.export_graph(
            graph_name=graph_name,
            output_path=str(target),
            export_format="png",
            overwrite="replace",
        )
        if not exported.success:
            return exported
        try:
            target = Path(exported.data["path"])
            metrics = inspect_png(
                target,
                expected_colors=expected_colors,
                tolerance=tolerance,
                watermark=exported.data["watermark"],
            )
        except (OSError, ValueError) as exc:
            return ResultEnvelope.fail(
                "GRAPH_PREVIEW_INVALID",
                str(exc),
                artifacts=exported.artifacts,
            )
        return ResultEnvelope.ok(
            {
                **(exported.data or {}),
                "preview_path": str(target),
                "pixel_metrics": metrics,
            },
            artifacts=exported.artifacts,
            warnings=[*exported.warnings, *metrics.get("warnings", [])],
            duration_ms=exported.duration_ms,
            origin_version=exported.origin_version,
        )

    @_owned_operation
    def create_plot(
        self,
        *,
        worksheet_name: str,
        graph_type: str,
        x_column: str | int,
        y_columns: list[str | int],
        label_column: str | int | None = None,
        graph_name: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> ResultEnvelope:
        try:
            raw_style = (options or {}).get("style")
            style = GraphStyle.model_validate(raw_style) if raw_style is not None else None
            if style:
                style.check_count(len(y_columns))
                if graph_type == "multi_layer":
                    raise ValueError("Style each existing layer separately for multi_layer")
            spec = build_graph_spec(
                graph_type=graph_type,
                x_column=str(x_column),
                y_columns=[str(value) for value in y_columns],
                options=options,
            )
        except ValueError as exc:
            return ResultEnvelope.fail("INVALID_GRAPH_REQUEST", str(exc))
        if label_column is not None and spec.graph_type != "multi_layer" and len(y_columns) != 1:
            return ResultEnvelope.fail(
                "INVALID_GRAPH_REQUEST",
                "label_column requires one Y column unless graph_type is multi_layer",
            )

        def create() -> dict[str, Any]:
            app = self._require_app()
            sheet = _resolve_worksheet(app, worksheet_name)
            x_index = _column_index(sheet, x_column)
            y_indices = [_column_index(sheet, value) for value in y_columns]
            label_column_obj = (
                _worksheet_column(sheet, label_column) if label_column is not None else None
            )
            prepared = (
                prepare_style(style, sheet, x_index, y_indices, spec.graph_type) if style else None
            )
            template = str(spec.options.get("template", "Origin"))
            created_name = app.CreatePage(
                ORIGIN_PAGE_GRAPH,
                graph_name or "",
                template,
                ORIGIN_CREATE_HIDDEN,
            )
            graph_layer = app.FindGraphLayer(created_name)
            if graph_layer is None:
                raise LookupError(f"Origin graph layer was not created: {created_name}")
            plot_type = {
                "line": ORIGIN_PLOT_LINE,
                "scatter": ORIGIN_PLOT_SCATTER,
                "line_symbol": ORIGIN_PLOT_LINESYMB,
                "semilog": ORIGIN_PLOT_LINE,
                "loglog": ORIGIN_PLOT_LINE,
                "bar": ORIGIN_PLOT_COLUMN,
                "multi_layer": ORIGIN_PLOT_LINESYMB,
            }[spec.graph_type]
            multi_layer = spec.graph_type == "multi_layer"
            layer = graph_layer
            for position, y_index in enumerate(y_indices):
                if multi_layer and position:
                    app.GraphPages.Item(created_name).Layers.Add()
                    layer = _resolve_graph_layer(app, f"[{created_name}]{position + 1}")
                plot = _add_xy_plot(app, layer, sheet, x_index, y_index, plot_type)
                if label_column_obj is not None:
                    _execute_graph_commands(
                        layer,
                        _data_plot_label_commands(plot, label_column_obj),
                        "Origin rejected the plot label binding",
                    )
                if multi_layer or position == len(y_indices) - 1:
                    commands = []
                    if spec.graph_type in {"semilog", "loglog"}:
                        commands.append(f"layer.y.type={SCALE_TYPES['log10']};")
                    if spec.graph_type == "loglog":
                        commands.append(f"layer.x.type={SCALE_TYPES['log10']};")
                    commands.append("rescale;")
                    _execute_graph_commands(layer, commands, "Origin rejected the graph scale")
            return {
                "graph_name": str(created_name),
                "graph_id": f"[{created_name}]1",
                "worksheet": worksheet_name,
                "graph_type": spec.graph_type,
                "x_column": x_column,
                "y_columns": y_columns,
                "label_column": label_column,
                "layers_created": len(y_indices) if multi_layer else 1,
                **(
                    {"style": apply_style(app, layer, style, prepared, spec.graph_type)}
                    if style
                    else {}
                ),
            }

        return self._submit(create)

    @_owned_operation
    def configure_graph(
        self,
        *,
        graph_name: str,
        options: Mapping[str, Any],
        labtalk: str | None = None,
    ) -> ResultEnvelope:
        try:
            if options.get("style") is not None:
                if len(options) > 1 or labtalk:
                    raise ValueError(
                        "Apply style separately from binding, categorical or raw graph commands"
                    )
                style = GraphStyle.model_validate(options["style"])

                def restyle():
                    app = self._require_app()
                    layer = _resolve_graph_layer(app, graph_name)
                    return {
                        "graph_name": graph_name,
                        "style": apply_style(app, layer, style),
                    }

                return self._submit(restyle, stage="style")
            commands = _graph_configuration_commands(options, labtalk)
            data_binding = normalize_graph_data_binding(options.get("data_binding"))
            categorical_style = normalize_categorical_style(options.get("categorical_style"))
            categorical_legend = normalize_categorical_legend(options.get("legend"))
            if categorical_legend and not categorical_style:
                raise ValueError(
                    "A categorical legend sourced from plot_style_mapping requires categorical_style"
                )
            if (
                categorical_legend
                and categorical_style
                and categorical_legend["plot_index"] != categorical_style["plot_index"]
            ):
                raise ValueError("legend and categorical_style plot_index must match")
        except (TypeError, ValueError) as exc:
            return ResultEnvelope.fail("INVALID_GRAPH_OPTIONS", str(exc))

        def configure_core() -> dict[str, Any]:
            app = self._require_app()
            layer = _resolve_graph_layer(app, graph_name)
            binding_commands: list[str] = []
            if data_binding:
                sheet = _resolve_worksheet(app, data_binding["worksheet_name"])
                x_index = _column_index(sheet, data_binding["x_column"])
                y_indices = [_column_index(sheet, column) for column in data_binding["y_columns"]]
                label_column_obj = (
                    _worksheet_column(sheet, data_binding["label_column"])
                    if data_binding.get("label_column") is not None
                    else None
                )
                old_plots = _collection_items(layer.DataPlots)
                new_plots: list[Any] = []
                try:
                    for y_index in y_indices:
                        plot = _add_xy_plot(
                            app,
                            layer,
                            sheet,
                            x_index,
                            y_index,
                            DATA_BINDING_PLOT_TYPES[data_binding["plot_type"]],
                        )
                        new_plots.append(plot)
                        if label_column_obj is not None:
                            binding_commands.extend(
                                _data_plot_label_commands(plot, label_column_obj)
                            )
                    _execute_graph_commands(
                        layer,
                        binding_commands,
                        "Origin rejected the replacement plot label binding",
                    )
                except Exception:
                    for plot in new_plots:
                        if any(_same_origin_object(plot, old) for old in old_plots):
                            continue
                        try:
                            plot.Destroy()
                        except Exception:
                            pass
                    raise
                for plot in old_plots:
                    if any(_same_origin_object(plot, new) for new in new_plots):
                        continue
                    if plot.Destroy() is False:
                        raise OSError("Origin could not remove an old data plot after rebinding")
            applied_commands = list(commands)
            categorical_result = None
            if categorical_style:
                category_commands, categorical_result = _categorical_style_commands(
                    app,
                    layer,
                    categorical_style,
                    data_binding,
                )
                applied_commands.extend(category_commands)
            _execute_graph_commands(
                layer,
                applied_commands,
                "Origin rejected the graph configuration commands",
            )
            return {
                "graph_name": graph_name,
                "options_applied": sorted(options),
                "commands_applied": len(binding_commands) + len(applied_commands),
                "data_binding": data_binding,
                "categorical_style": categorical_result,
                "legend": categorical_legend,
            }

        configured = self._submit(configure_core)
        if not configured.success or not categorical_legend:
            return configured

        def configure_legend() -> dict[str, Any]:
            app = self._require_app()
            layer = _resolve_graph_layer(app, graph_name)
            if categorical_legend["replace_existing"]:
                for object_name in ("CategoryKey", "Legend"):
                    try:
                        # Origin can report failure after actually removing a label.
                        # Verify object state below instead of trusting this return value.
                        layer.Execute(f"label -r {object_name};")
                    except Exception:
                        pass
            categorical_result = configured.data["categorical_style"]
            legend_commands = _categorical_legend_commands(
                categorical_legend,
                categorical_result,
            )
            _execute_graph_commands(
                layer,
                legend_commands[:1],
                "Origin rejected categorical Legend creation",
            )
            _execute_graph_commands(
                layer,
                legend_commands[1:],
                "Origin rejected categorical Legend formatting",
            )
            expected_entries = len(categorical_result["category_counts"])
            if categorical_legend["show_all_categories"]:
                expected_entries += len(categorical_result["unused_categories"])
            _verify_categorical_legend(
                app,
                layer,
                categorical_legend["replace_existing"],
                expected_entries=expected_entries,
            )
            return {"commands_applied": len(legend_commands)}

        legend_result = self._submit(configure_legend)
        if not legend_result.success:
            return replace(
                legend_result,
                data={
                    "graph_name": graph_name,
                    "configuration_applied": True,
                    "legend_verified": False,
                },
                warnings=[
                    *legend_result.warnings,
                    "Graph configuration was applied before categorical Legend verification failed",
                ],
                duration_ms=(configured.duration_ms or 0) + (legend_result.duration_ms or 0),
            )
        return ResultEnvelope.ok(
            {
                **configured.data,
                "commands_applied": configured.data["commands_applied"]
                + legend_result.data["commands_applied"],
            },
            warnings=[*configured.warnings, *legend_result.warnings],
            duration_ms=(configured.duration_ms or 0) + (legend_result.duration_ms or 0),
        )

    @_serialized_operation
    def export_graph(
        self,
        *,
        graph_name: str,
        output_path: str,
        export_format: str,
        overwrite: str = "skip",
        repair_text_overlines: bool = False,
    ) -> ResultEnvelope:
        try:
            fmt = normalize_export_format(export_format)
        except ValueError as exc:
            return ResultEnvelope.fail("UNSUPPORTED_EXPORT", str(exc))
        if repair_text_overlines and fmt != "svg":
            return ResultEnvelope.fail("INVALID_EXPORT_FORMAT", "Text overline repair requires SVG")
        if fmt == "svg" and not _origin_version_at_least(self._origin_version, (9, 85)):
            return ResultEnvelope.fail(
                "UNSUPPORTED_EXPORT_FOR_VERSION",
                "Origin 2021 (9.8) expGraph does not support SVG export",
                data={
                    "format": fmt,
                    "detected_origin": self._origin_version,
                    "supported_formats": ["pdf", "png", "tif"],
                    "command_executed": False,
                },
            )
        target = Path(output_path).expanduser().resolve()
        if not target.suffix:
            target = target.with_suffix(f".{fmt}")
        if target.suffix.lower() not in export_suffixes(fmt):
            return ResultEnvelope.fail(
                "INVALID_EXPORT_PATH", f"Output extension does not match {fmt}"
            )
        if target.exists() and overwrite == "skip":
            return ResultEnvelope.fail("OUTPUT_EXISTS", f"Graph export already exists: {target}")
        if overwrite not in {"skip", "rename", "replace"}:
            return ResultEnvelope.fail(
                "INVALID_OVERWRITE", "overwrite must be skip, rename, or replace"
            )

        def export() -> dict[str, Any]:
            app = self._require_app()
            _resolve_graph_layer(app, graph_name)
            script = (
                f"expGraph export:=specified pages:={_labtalk_quote(_graph_page_name(graph_name))} "
                f"type:={fmt} path:={_labtalk_quote(staging)} filename:=graph overwrite:=replace;"
            )
            if app.Execute(script) in (False, 0):
                raise LabTalkExecutionError("Origin graph export command failed")
            return {"graph_name": graph_name, "format": fmt}

        # A private directory makes stale siblings impossible and keeps any previous
        # good export intact if Origin rejects, mislabels or watermarks its output.
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent, prefix="origin-export-") as staging:
                result = self._submit(export, stage="export_graph")
                if not result.success:
                    return result
                rendered = Path(staging) / f"graph.{fmt}"
                if fmt == "tif" and not rendered.exists():
                    rendered = rendered.with_suffix(".tiff")
                validate_export_path(rendered, kind=fmt)
                watermark = inspect_export_watermark(rendered)
                data = {**result.data, "watermark": watermark}
                if watermark["status"] == "detected":
                    diagnostic = publish_export(
                        rendered,
                        target.with_stem(f"{target.stem}-watermarked"),
                        "rename",
                    )
                    return ResultEnvelope.fail(
                        "LICENSE_WATERMARK_DETECTED",
                        "Origin demo watermark detected. Export retained for diagnosis only.",
                        data={**data, "path": str(diagnostic)},
                        artifacts=[Artifact(str(diagnostic), "watermarked_graph_export")],
                    )
                if repair_text_overlines:
                    if watermark["status"] != "not_detected" or not (
                        self._origin_version or ""
                    ).startswith("10.1."):
                        data["hidden_overbars"] = 0
                    else:
                        data["hidden_overbars"] = format_svg_text(rendered)
                        validate_export_path(rendered, kind=fmt)
                actual = publish_export(rendered, target, overwrite)
        except FileExistsError as exc:
            return ResultEnvelope.fail("OUTPUT_EXISTS", str(exc))
        except (OSError, ValueError, SyntaxError) as exc:
            return ResultEnvelope.fail("EXPORT_VALIDATION_FAILED", str(exc))
        warnings = list(result.warnings)
        if data.get("hidden_overbars"):
            warnings.append(
                f"SVG: hid {data['hidden_overbars']} Origin 2024 text overlines. Check intentional math bars."
            )
        elif (self._origin_version or "").startswith("10.1."):
            warnings.append(
                "Check for unexpected lines above titles or legend text in Origin 2024 exports (OriginLab FAQ-1203)."
            )
        if watermark["status"] == "indeterminate":
            warnings.append(
                "Watermark inspection was inconclusive. Review the exported graph visually."
            )
        return ResultEnvelope.ok(
            {**data, "path": str(actual)},
            warnings=warnings,
            artifacts=[Artifact(str(actual), "graph_export")],
        )
