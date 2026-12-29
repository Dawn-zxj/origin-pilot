"""Resolve plotted datasets and build categorical styling commands."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any
from uuid import uuid4

from .constants import ORIGIN_PLOT_DESIGNATION_X
from .errors import (
    LabTalkExecutionError,
)
from .graph_support import (
    CATEGORY_FILLS,
    CATEGORY_SHAPES,
)
from .project_support import (
    collection_items as _collection_items,
    required_attr as _required_attr,
    required_collection_items as _required_collection_items,
    safe_attr as _safe_attr,
    safe_call as _safe_call,
)
from .worksheet_io import _column_string_values, _resolve_worksheet, _worksheet_column


def _origin_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "###" or re.fullmatch(r"%\s*\([^)]*\)", text):
        return None
    return text


def _origin_data_reference(obj: Any) -> str | None:
    dataset_name = _origin_text(_safe_call(obj, "GetDatasetName"))
    if dataset_name:
        return dataset_name
    return _origin_text(_safe_attr(obj, "Range"))


def _data_plot_label_commands(plot: Any, label_column: Any) -> list[str]:
    plot_reference = _origin_data_reference(plot)
    label_reference = _origin_data_reference(label_column)
    if not plot_reference or not label_reference:
        raise LookupError("Origin did not expose stable dataset references for plot labels")
    return [
        f"set {plot_reference} -q 1;",
        f"set {plot_reference} -qm 5;",
        f"set {plot_reference} -j -qms %({label_reference}[i]$);",
    ]


def _parse_origin_column_reference(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(
        r'\[([^\]]+)\]([^!]+)!Col\(\s*(?:"([^"]+)"|([^\)]+))\s*\)',
        value.strip(),
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    column = (match.group(3) or match.group(4) or "").strip()
    return f"[{match.group(1)}]{match.group(2)}", column


def _worksheet_column_catalog(app: Any) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for page in _required_collection_items(_required_attr(app, "WorksheetPages")):
        workbook_name = str(_safe_attr(page, "Name", ""))
        for raw_sheet in _required_collection_items(_required_attr(page, "Layers")):
            sheet_name = str(_safe_attr(raw_sheet, "Name", ""))
            sheet = raw_sheet
            if workbook_name and sheet_name:
                try:
                    sheet = app.FindWorksheet(f"[{workbook_name}]{sheet_name}") or raw_sheet
                except Exception:
                    sheet = raw_sheet
            columns = _required_attr(sheet, "Columns") or _required_attr(sheet, "DataObjectBases")
            for position, column in enumerate(_required_collection_items(columns)):
                catalog.append(
                    {
                        "workbook": workbook_name,
                        "worksheet": sheet_name,
                        "sheet": sheet,
                        "column": column,
                        "index": _safe_attr(column, "Index", position),
                        "name": _origin_text(_safe_attr(column, "Name")),
                        "long_name": _origin_text(_safe_attr(column, "LongName")),
                        "dataset_name": _origin_text(_safe_call(column, "GetDatasetName")),
                        "range": _origin_text(_safe_attr(column, "Range")),
                        "plot_designation": _safe_attr(column, "PlotDesignation"),
                    }
                )
    return catalog


def _range_without_rows(value: str | None) -> str | None:
    if value is None:
        return None
    return re.sub(r"\[[^\[\]]*:[^\[\]]*\]$", "", value).strip()


def _column_source_matches(entry: Mapping[str, Any], *values: Any) -> bool:
    candidates = {
        str(candidate).casefold()
        for candidate in (
            entry.get("name"),
            entry.get("long_name"),
            entry.get("dataset_name"),
            _range_without_rows(entry.get("range")),
        )
        if candidate
    }
    for raw_value in values:
        value = _origin_text(raw_value)
        if not value:
            continue
        normalized = _range_without_rows(value)
        if normalized and normalized.casefold() in candidates:
            return True
        parsed = _parse_origin_column_reference(normalized)
        if parsed and parsed[1].casefold() in candidates:
            return True
    return False


def _catalog_column(
    catalog: Iterable[Mapping[str, Any]],
    *values: Any,
    workbook: str | None = None,
    worksheet: str | None = None,
) -> Mapping[str, Any] | None:
    for entry in catalog:
        if workbook and str(entry.get("workbook", "")).casefold() != workbook.casefold():
            continue
        if worksheet and str(entry.get("worksheet", "")).casefold() != worksheet.casefold():
            continue
        if _column_source_matches(entry, *values):
            return entry
    return None


def _categorical_style_commands(
    app: Any,
    layer: Any,
    style: Mapping[str, Any],
    data_binding: Mapping[str, Any] | None,
) -> tuple[list[str], dict[str, Any]]:
    plots = _collection_items(_safe_attr(layer, "DataPlots"))
    plot_index = int(style["plot_index"])
    if plot_index > len(plots):
        raise LookupError(f"Origin data plot {plot_index} does not exist in the graph layer")
    plot = plots[plot_index - 1]
    parsed_reference = _parse_origin_column_reference(style["category_column"])
    worksheet_name = style.get("worksheet_name")
    column_identifier: Any = style["category_column"]
    if parsed_reference:
        worksheet_name, column_identifier = parsed_reference
    elif not worksheet_name and data_binding:
        worksheet_name = data_binding["worksheet_name"]
    if not worksheet_name:
        catalog = _worksheet_column_catalog(app)
        source = _catalog_column(catalog, _origin_data_reference(plot))
        if source:
            worksheet_name = f"[{source['workbook']}]{source['worksheet']}"
    if not worksheet_name:
        raise ValueError(
            "categorical_style requires worksheet_name unless category_column is a full Origin range"
        )
    sheet = _resolve_worksheet(app, str(worksheet_name))
    column = _worksheet_column(sheet, column_identifier)
    category_reference = _origin_data_reference(column)
    plot_reference = None
    if data_binding:
        y_columns = data_binding["y_columns"]
        if plot_index > len(y_columns):
            raise LookupError(
                f"categorical_style plot_index {plot_index} has no matching data_binding Y column"
            )
        plot_sheet = _resolve_worksheet(app, data_binding["worksheet_name"])
        y_column = _worksheet_column(plot_sheet, y_columns[plot_index - 1])
        plot_reference = _origin_data_reference(y_column)
    if not plot_reference:
        plot_reference = _origin_data_reference(plot)
    if not category_reference or not plot_reference:
        raise LookupError("Origin did not expose stable dataset references for categorical styling")
    row_count = int(_safe_attr(sheet, "Rows", 0) or 0)
    category_values = [str(value) for value in _column_string_values(column, 0, row_count - 1)]
    categories = style["categories"]
    unmapped = sorted(set(category_values) - set(categories))
    if unmapped:
        raise ValueError(
            "categorical_style has no mapping for worksheet values: "
            + ", ".join(repr(value) for value in unmapped)
        )
    commands = [
        f"set {category_reference} -dc 1;",
        f"set {plot_reference} -ksn {category_reference};",
        f"set {plot_reference} -c {category_reference};",
        f"set {plot_reference} -csfn {category_reference};",
    ]
    category_rows: dict[str, int] = {}
    for row, category in enumerate(category_values, start=1):
        category_rows.setdefault(category, row)
        point_style = categories[category]
        if "shape" in point_style:
            commands.append(
                f"set {plot_reference} {row} -k {CATEGORY_SHAPES[point_style['shape']]};"
            )
        if "fill" in point_style:
            commands.append(
                f"set {plot_reference} {row} -kf {CATEGORY_FILLS[point_style['fill']]};"
            )
        if "color" in point_style:
            color = point_style["color"]
            commands.append(f'set {plot_reference} {row} -c color("{color}");')
            commands.append(f'set {plot_reference} {row} -csf color("{color}");')
        if "size" in point_style:
            commands.append(f"set {plot_reference} {row} -z {float(point_style['size'])};")
    counts = Counter(category_values)
    return commands, {
        "plot_index": plot_index,
        "worksheet_name": str(worksheet_name),
        "category_column": style["category_column"],
        "category_dataset": category_reference,
        "plot_dataset": plot_reference,
        "category_counts": dict(counts),
        "category_order": list(categories),
        "category_rows": category_rows,
        "unused_categories": [name for name in categories if name not in counts],
        "rows_styled": len(category_values),
    }


def _categorical_legend_commands(
    legend: Mapping[str, Any],
    categorical_result: Mapping[str, Any],
) -> list[str]:
    if not categorical_result["category_counts"]:
        raise LabTalkExecutionError("Categorical Legend has no populated category entries")
    if legend["show_all_categories"] and categorical_result["unused_categories"]:
        unused = ", ".join(categorical_result["unused_categories"])
        raise LabTalkExecutionError(
            f"Cannot render unused categorical Legend entries without sample points: {unused}"
        )
    show_all = 1 if legend["show_all_categories"] else 0
    commands = [f"legendcat mode:=2 combine:=1 showall:={show_all};"]
    if legend["font_size"] is not None:
        commands.append(f"Legend.fsize={legend['font_size']};")
    if legend["line_spacing"] is not None:
        commands.append(f"Legend.vgap={legend['line_spacing']};")
    commands.append(f"Legend.background={1 if legend['border'] else 0};")
    return commands


def _verify_categorical_legend(
    app: Any,
    layer: Any,
    replace_existing: bool,
    expected_entries: int | None = None,
) -> None:
    def verify_text(text: str | None) -> bool:
        if not text:
            return False
        normalized = re.sub(r"%\(CRLF\)", "\n", text, flags=re.IGNORECASE)
        entry_count = len([line for line in normalized.splitlines() if line.strip()])
        if expected_entries is None or entry_count == expected_entries:
            return True
        raise LabTalkExecutionError(
            "Origin categorical Legend entry count differs from the configured categories: "
            f"expected {expected_entries}, got {entry_count}"
        )

    graph_objects = _safe_attr(layer, "GraphObjects")
    items = _collection_items(graph_objects) if graph_objects is not None else []
    names = [str(_safe_attr(item, "Name", "")) for item in items]
    if replace_existing and any(name.casefold() == "categorykey" for name in names):
        raise LabTalkExecutionError("Origin did not remove the legacy CategoryKey object")
    enumerated_legends = [
        item for item, name in zip(items, names, strict=True) if name.casefold() == "legend"
    ]
    if len(enumerated_legends) > 1:
        raise LabTalkExecutionError("Origin left more than one named categorical Legend")

    legend = None
    if graph_objects is not None:
        try:
            item_method = getattr(graph_objects, "Item", None)
            if callable(item_method):
                legend = item_method("Legend")
            elif callable(graph_objects):
                legend = graph_objects("Legend")
        except Exception:
            legend = None
    if legend is None and enumerated_legends:
        legend = enumerated_legends[0]
    if legend is not None:
        legend_text = _origin_text(_safe_attr(legend, "Text"))
        if verify_text(legend_text):
            return

    executor = getattr(layer, "Execute", None)
    if not callable(executor):
        executor = getattr(app, "Execute", None)
    reader = getattr(layer, "LTStr", None)
    if not callable(reader):
        reader = getattr(app, "LTStr", None)
    if callable(executor) and callable(reader):
        prefix = f"cxlegend{uuid4().hex[:6]}"
        name_variable = f"{prefix}name"
        text_variable = f"{prefix}text"
        script = f'{name_variable}$="%(Legend.name$)";{text_variable}$="%(Legend.text$)";'
        if executor(script) is not False:
            try:
                _origin_text(reader(name_variable))
                legend_text = _origin_text(reader(text_variable))
            finally:
                try:
                    executor(f"del -v {name_variable}$;del -v {text_variable}$;")
                except Exception:
                    pass
            if verify_text(legend_text):
                return
    raise LabTalkExecutionError("Origin did not expose a populated native categorical Legend")


def _execute_graph_commands(layer: Any, commands: list[str], failure_message: str) -> None:
    if not commands:
        return
    if layer.Execute("".join(commands)) in (False, 0):
        raise LabTalkExecutionError(failure_message)


def _plot_substitution_values(app: Any, layer: Any, plot_index: int) -> dict[str, str | None]:
    tokens = {
        "source_workbook": f"%({plot_index},@W)",
        "source_worksheet": f"%({plot_index},@WS)",
        "x_dataset_name": f"%({plot_index}X,@D)",
        "x_range": f"%({plot_index}X,@R)",
        "x_long_name": f"%({plot_index}X,@L)",
        "y_dataset_name": f"%({plot_index}Y,@D)",
        "y_range": f"%({plot_index}Y,@R)",
        "y_long_name": f"%({plot_index}Y,@L)",
        "label_dataset_name": f"%({plot_index}L,@D)",
        "label_range": f"%({plot_index}L,@R)",
        "label_long_name": f"%({plot_index}L,@L)",
    }
    prefix = f"cx{uuid4().hex[:6]}"
    variables = {field: f"{prefix}{position}" for position, field in enumerate(tokens)}
    script = "".join(f'{variables[field]}$="{token}";' for field, token in tokens.items())
    executor = getattr(layer, "Execute", None)
    if not callable(executor):
        return {field: None for field in tokens}
    try:
        if executor(script) is False:
            return {field: None for field in tokens}
        reader = getattr(layer, "LTStr", None)
        if not callable(reader):
            reader = getattr(app, "LTStr", None)
        if not callable(reader):
            return {field: None for field in tokens}
        values = {field: _origin_text(reader(variable)) for field, variable in variables.items()}
        try:
            executor("".join(f"del -v {variable}$;" for variable in variables.values()))
        except Exception:
            pass
        return values
    except Exception:
        return {field: None for field in tokens}


def _custom_label_dataset_reference(value: Any) -> str | None:
    if value is None:
        return None
    match = re.fullmatch(r"%\((.+)\[i\]\$\)", str(value).strip(), flags=re.IGNORECASE)
    return _origin_text(match.group(1)) if match else None


def _plot_custom_label_dataset_reference(app: Any, layer: Any, plot_reference: str) -> str | None:
    executor = getattr(layer, "Execute", None)
    if not callable(executor):
        return None
    reader = getattr(layer, "LTStr", None)
    if not callable(reader):
        reader = getattr(app, "LTStr", None)
    if not callable(reader):
        return None
    variable = f"cxlabel{uuid4().hex[:6]}"
    try:
        if executor(f"get {plot_reference} -qms {variable}$;") is False:
            return None
        return _custom_label_dataset_reference(reader(variable))
    except Exception:
        return None
    finally:
        try:
            executor(f"del -v {variable}$;")
        except Exception:
            pass


def _designated_column(
    catalog: Iterable[Mapping[str, Any]],
    designation: int,
    *,
    workbook: str | None,
    worksheet: str | None,
) -> Mapping[str, Any] | None:
    for entry in catalog:
        if workbook and str(entry.get("workbook", "")).casefold() != workbook.casefold():
            continue
        if worksheet and str(entry.get("worksheet", "")).casefold() != worksheet.casefold():
            continue
        try:
            if int(entry.get("plot_designation")) == designation:
                return entry
        except (TypeError, ValueError):
            continue
    return None


def _role_column_name(entry: Mapping[str, Any] | None, range_value: str | None) -> str | None:
    if entry and entry.get("name"):
        return str(entry["name"])
    value = _origin_text(range_value)
    if value and re.fullmatch(r"[A-Za-z]{1,3}", value):
        return value.upper()
    parsed = _parse_origin_column_reference(value)
    return parsed[1] if parsed else None


def _describe_data_plot(
    app: Any,
    layer: Any,
    source: Any,
    base: Mapping[str, Any],
    *,
    graph_name: str,
    layer_position: int,
    plot_index: int,
    catalog: list[dict[str, Any]],
) -> dict[str, Any]:
    substitutions = _plot_substitution_values(app, layer, plot_index)
    dataset_name = _origin_text(_safe_call(source, "GetDatasetName")) or _origin_text(
        base.get("name")
    )
    workbook = substitutions["source_workbook"]
    worksheet = substitutions["source_worksheet"]
    y_entry = _catalog_column(
        catalog,
        substitutions["y_dataset_name"],
        substitutions["y_range"],
        dataset_name,
        workbook=workbook,
        worksheet=worksheet,
    )
    if y_entry is None:
        y_entry = _catalog_column(
            catalog,
            substitutions["y_dataset_name"],
            substitutions["y_range"],
            dataset_name,
        )
    if y_entry:
        workbook = str(y_entry["workbook"]) or workbook
        worksheet = str(y_entry["worksheet"]) or worksheet
    x_entry = _catalog_column(
        catalog,
        substitutions["x_dataset_name"],
        substitutions["x_range"],
        workbook=workbook,
        worksheet=worksheet,
    )
    if x_entry is None:
        x_entry = _designated_column(
            catalog,
            ORIGIN_PLOT_DESIGNATION_X,
            workbook=workbook,
            worksheet=worksheet,
        )
    label_form = _origin_text(_safe_call(source, "GetStrProp", "label.form"))
    label_visible = _safe_call(source, "GetNumProp", "label.show")
    label_reference = _custom_label_dataset_reference(label_form)
    if label_visible and not label_reference and dataset_name:
        label_reference = _plot_custom_label_dataset_reference(
            app,
            layer,
            dataset_name,
        )
    has_label_role = any(
        substitutions[field] for field in ("label_dataset_name", "label_range", "label_long_name")
    ) or bool(label_visible and (label_reference or label_form))
    label_entry = None
    if has_label_role:
        label_entry = _catalog_column(
            catalog,
            substitutions["label_dataset_name"],
            substitutions["label_range"],
            label_reference,
            label_form,
            workbook=workbook,
            worksheet=worksheet,
        )
    label_source_status = (
        "resolved" if label_entry is not None else ("unresolved" if has_label_role else "none")
    )
    result = dict(base)
    result.update(
        {
            "type": "DataPlot",
            "origin_type_name": _origin_text(base.get("type")),
            "graph": graph_name,
            "layer": layer_position,
            "plot_index": plot_index,
            "dataset_name": dataset_name,
            "source_workbook": workbook,
            "source_worksheet": worksheet,
            "x_column": _role_column_name(x_entry, substitutions["x_range"]),
            "x_long_name": substitutions["x_long_name"]
            or (str(x_entry["long_name"]) if x_entry and x_entry.get("long_name") else None),
            "x_dataset_name": substitutions["x_dataset_name"]
            or (str(x_entry["dataset_name"]) if x_entry and x_entry.get("dataset_name") else None),
            "x_range": substitutions["x_range"]
            or (str(x_entry["range"]) if x_entry and x_entry.get("range") else None),
            "y_column": _role_column_name(y_entry, substitutions["y_range"]),
            "y_long_name": substitutions["y_long_name"]
            or (str(y_entry["long_name"]) if y_entry and y_entry.get("long_name") else None),
            "y_dataset_name": substitutions["y_dataset_name"]
            or (
                str(y_entry["dataset_name"])
                if y_entry and y_entry.get("dataset_name")
                else dataset_name
            ),
            "y_range": substitutions["y_range"]
            or (str(y_entry["range"]) if y_entry and y_entry.get("range") else None),
            "label_source_status": label_source_status,
            "label_column": _role_column_name(label_entry, substitutions["label_range"])
            if label_entry is not None
            else None,
            "label_long_name": (
                substitutions["label_long_name"]
                or (
                    str(label_entry["long_name"])
                    if label_entry and label_entry.get("long_name")
                    else None
                )
            )
            if label_entry is not None
            else None,
            "label_dataset_name": (
                substitutions["label_dataset_name"]
                or (
                    str(label_entry["dataset_name"])
                    if label_entry and label_entry.get("dataset_name")
                    else None
                )
            )
            if label_entry is not None
            else None,
            "label_range": (
                substitutions["label_range"]
                or (str(label_entry["range"]) if label_entry and label_entry.get("range") else None)
            )
            if label_entry is not None
            else None,
        }
    )
    return result
