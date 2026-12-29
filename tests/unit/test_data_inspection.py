import csv
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import openpyxl
import pytest

from origin_com_automation.data_inspection import DataInspectionError, inspect_data_source


def test_csv_inspection_profiles_numeric_text_mixed_and_missing_columns(tmp_path: Path):
    source = tmp_path / "mixed.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Lch", "Ion", "Rc", "Unit"])
        writer.writerow([0.041, 2260, "NA", "uA/um"])
        writer.writerow([0.080, 1800, "~1", "uA/um"])
        writer.writerow([0.120, 950, 0.42, "uA/um"])

    result = inspect_data_source(source, has_header=True)
    profiles = {item["label"]: item for item in result["column_profiles"]}

    assert result["file_type"] == "csv"
    assert result["rows"] == 3
    assert result["columns"] == 4
    assert len(result["source_sha256"]) == 64
    assert profiles["Ion"]["numeric_count"] == 3
    assert profiles["Ion"]["first_non_empty"] == 2260
    assert profiles["Ion"]["last_non_empty"] == 950
    assert profiles["Rc"]["numeric_count"] == 1
    assert profiles["Rc"]["text_count"] == 2
    assert profiles["Rc"]["inferred_type"] == "mixed"


def test_xlsx_inspection_selects_named_sheet_and_preserves_unicode_labels(tmp_path: Path):
    source = tmp_path / "benchmark.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["长度 (µm)", "Ion (µA/µm)", "Class"])
    sheet.append([0.1, 2260, "this work"])
    sheet.append([0.2, 950, None])
    workbook.create_sheet("Notes").append(["not data"])
    workbook.save(source)

    result = inspect_data_source(source, sheet_name="Data", has_header=True)

    assert result["sheets"] == ["Data", "Notes"]
    assert result["selected_sheet"] == "Data"
    assert result["labels"] == ["长度 (µm)", "Ion (µA/µm)", "Class"]
    assert result["column_profiles"][2]["missing_count"] == 1


def test_inspection_rejects_missing_sheet_and_unsupported_extension(tmp_path: Path):
    source = tmp_path / "data.xlsx"
    openpyxl.Workbook().save(source)

    with pytest.raises(DataInspectionError, match="worksheet"):
        inspect_data_source(source, sheet_name="Missing")

    unsupported = tmp_path / "data.json"
    unsupported.write_text("{}", encoding="utf-8")
    with pytest.raises(DataInspectionError, match="Unsupported"):
        inspect_data_source(unsupported)


def test_inspection_preserves_text_identifiers_and_detects_tab_delimited_txt(tmp_path):
    source = tmp_path / "samples.txt"
    source.write_text("Device\tId\n0012\t1.5e-15\n0013\t3e-15\n", encoding="utf-8")
    result = inspect_data_source(source)
    assert result["labels"] == ["Device", "Id"]
    assert result["column_profiles"][0]["first_non_empty"] == "0012"
    assert result["column_profiles"][1]["last_non_empty"] == 3e-15


def test_excel_text_is_not_reinterpreted_as_a_numeric_cell(tmp_path):
    source = tmp_path / "identifiers.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["Code", "Value"])
    book.active.append(["0025", 1.0])
    book.save(source)
    profile = inspect_data_source(source)["column_profiles"][0]
    assert profile["text_count"] == 1 and profile["first_non_empty"] == "0025"


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_txt_whitespace_handles_quoted_fields_and_legacy_text(tmp_path, encoding):
    source = tmp_path / "instrument.txt"
    source.write_text(
        '  "Device ID"   电压   电流   \n "sample 1"  0.0  1.25E-9\n0012 0.1   2.43E-9\n',
        encoding=encoding,
    )
    result = inspect_data_source(source)
    assert result["labels"] == ["Device ID", "电压", "电流"]
    assert result["column_profiles"][0]["first_non_empty"] == "sample 1"
    assert result["column_profiles"][0]["last_non_empty"] == "0012"
    assert result["column_profiles"][2]["last_non_empty"] == 2.43e-9


@pytest.mark.parametrize("sep", [",", "\t"])
def test_txt_delimiters_preserve_empty_fields_and_single_column_titles(tmp_path, sep):
    source = tmp_path / "data.txt"
    source.write_text(f"X{sep}Y{sep}Z\n1{sep}{sep}3\n", encoding="utf-8")
    result = inspect_data_source(source)
    assert result["column_profiles"][1]["missing_count"] == 1
    source.write_text("Voltage (V)\n1\n2\n", encoding="utf-8")
    assert inspect_data_source(source)["labels"] == ["Voltage (V)"]


def test_excel_missing_formula_cache_identifies_cell_in_selected_sheet(tmp_path):
    source = tmp_path / "data.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["X", "Y"])
    book.active.append([1, None])
    book.active["B2"].number_format = "0.00"
    formulas = book.create_sheet("Calculated")
    formulas.append(["X", "Y"])
    formulas.append([2, "=A2*3"])
    book.save(source)
    assert inspect_data_source(source)["column_profiles"][1]["missing_count"] == 1
    with pytest.raises(DataInspectionError, match="Calculated!B2.*Recalculate"):
        inspect_data_source(source, sheet_name="Calculated")


def test_excel_cached_formula_uses_calculated_value(tmp_path):
    # openpyxl writes no cached values, so simulate an Excel recalculation.
    source = tmp_path / "data.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["X", "Y"])
    book.active.append([2, "=A2*3"])
    book.save(source)
    cached = tmp_path / "cached.xlsx"
    with ZipFile(source) as src, ZipFile(cached, "w") as dest:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                sheet = ElementTree.fromstring(data)
                cell = sheet.find(".//{*}c[@r='B2']/{*}v")
                cell.text = "6"
                data = ElementTree.tostring(sheet)
            dest.writestr(item, data)
    assert inspect_data_source(cached)["column_profiles"][1]["first_non_empty"] == 6


def test_txt_instrument_headers_keep_their_units(tmp_path):
    source = tmp_path / "sweep.txt"
    source.write_text("Voltage (V)  Current [A]\n0 1e-10\n1 2e-10\n", encoding="utf-8")
    result = inspect_data_source(source)
    assert result["labels"] == ["Voltage (V)", "Current [A]"]
    assert result["column_profiles"][1]["first_non_empty"] == 1e-10
