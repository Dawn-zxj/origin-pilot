from pathlib import Path
from types import SimpleNamespace

import pytest

from origin_com_automation.com.origin_api import OriginController


class InlineWorker:
    def submit(self, fn, *, timeout=None):
        return fn()


class Collection:
    def __init__(self, items, factory=None):
        self.items = items
        self.factory = factory
        self.Count = len(items)

    def Item(self, index):
        if isinstance(index, str):
            return next(
                item
                for item in self.items
                if index in {getattr(item, "Name", None), getattr(item, "LongName", None)}
            )
        return self.items[index]

    def Add(self):
        item = self.factory() if self.factory else None
        self.items.append(item)
        self.Count = len(self.items)
        return item


class Column:
    def __init__(self, name):
        self.Name = name
        self.LongName = name
        self.DataFormat = 0


class Connector:
    def __init__(self):
        self.Source = ""
        self.Type = ""
        self.Connected = False
        self.refreshes = 0

    def Connect(self, source, connector_type, keep_connector):
        self.Source = source
        self.Type = connector_type
        self.Connected = bool(keep_connector)
        return True

    def Refresh(self):
        self.refreshes += 1
        return True

    def Disconnect(self, keep_data):
        self.Connected = False
        self.keep_data = keep_data
        return True


class Sheet:
    def __init__(self, rows, columns):
        self.data = [list(row) for row in rows]
        self.Columns = Collection([Column(name) for name in columns])
        self.Rows = len(rows)
        self.Cols = len(columns)
        self.Connector = Connector()

    def GetData(self, r1, c1, r2, c2, data_format):
        end_row = len(self.data) if r2 == -1 else r2 + 1
        end_col = self.Cols if c2 == -1 else c2 + 1
        return tuple(tuple(row[c1:end_col]) for row in self.data[r1:end_row])

    def SetData(self, values, row, column):
        self.data = [list(item) for item in values]
        self.Rows = len(self.data)
        self.Cols = len(self.data[0]) if self.data else 0
        return True


class Matrix:
    def __init__(self):
        self.Name = "MSheet1"
        self.data = [[0.0]]
        self.scripts = []

    def SetData(self, values, row, column):
        self.data = [list(item) for item in values]
        return True

    def GetData(self, r1=0, c1=0, r2=-1, c2=-1):
        return tuple(tuple(item) for item in self.data)

    def Execute(self, script):
        self.scripts.append(script)
        return True


class ImagePage:
    def __init__(self):
        self.Name = "Image1"
        self.LongName = "Image1"
        self.Source = ""
        self.Width = 10
        self.Height = 20

    def Import(self, path):
        self.Source = path
        return True

    def Export(self, path):
        Path(path).write_bytes(b"image-output")
        return True


class Page:
    def __init__(self, name, layer):
        self.Name = name
        self.LongName = name
        self.Layers = Collection([layer])


class ObjectApp:
    Version = "10.1.0.178"

    def __init__(self):
        self.scripts = []
        self.sheets = {
            "[Book1]Data": Sheet([["a", 2], ["b", 1]], ["group", "x"]),
            "[Book1]Out": Sheet([], ["group", "x"]),
        }
        self.matrix = Matrix()
        self.image = ImagePage()
        self.MatrixPages = Collection(
            [], factory=lambda: Page("MBook1", self.matrix)
        )
        self.ImagePages = Collection([], factory=lambda: ImagePage())

    def Execute(self, script):
        self.scripts.append(script)
        return True

    def FindWorksheet(self, ref):
        return self.sheets.get(ref)

    def FindMatrixSheet(self, ref):
        return self.matrix if ref == "[MBook1]MSheet1" else None

    def FindImagePage(self, ref):
        return self.image if ref == "Image1" else None


def owned_controller(app):
    controller = OriginController(worker=InlineWorker())
    controller._app = app
    record = controller.sessions.register(
        progid="Origin.Application", pid=321, owned=True, visible=False
    )
    controller._session_id = record.session_id
    return controller


def test_controller_transforms_and_verifies_destination_worksheet():
    app = ObjectApp()
    result = owned_controller(app).transform_worksheet(
        source_ref="[Book1]Data",
        destination_ref="[Book1]Out",
        action="sort",
        options={"by": ["x"], "ascending": True},
    )
    assert result.success is True
    assert result.data["readback_verified"] is True
    assert app.sheets["[Book1]Out"].data == [["b", 1], ["a", 2]]


def test_controller_connector_lifecycle_verifies_state(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    controller = owned_controller(ObjectApp())
    created = controller.manage_connector(
        action="create",
        worksheet_ref="[Book1]Data",
        source=str(source),
        connector_type="csv",
        keep_connector=True,
    )
    refreshed = controller.manage_connector(action="refresh", worksheet_ref="[Book1]Data")
    disconnected = controller.manage_connector(
        action="disconnect", worksheet_ref="[Book1]Data", keep_data=True
    )
    assert created.success and created.data["connected"] is True
    assert created.data["auto_recalculation_flushed"] is True
    assert refreshed.success and refreshed.data["refresh_count"] == 1
    assert refreshed.data["auto_recalculation_flushed"] is True
    assert disconnected.success and disconnected.data["connected"] is False
    assert controller._app.scripts == ["run -p au;", "run -p au;"]


def test_controller_uses_native_data_connector_when_wrapper_is_absent(tmp_path):
    source = tmp_path / "native.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")

    class Book:
        def __init__(self):
            self.connector_type = ""

        def GetStrProp(self, name):
            return self.connector_type if name == "DC.Type" else ""

    class NativeSheet(Sheet):
        def __init__(self):
            super().__init__([[1, 2]], ["x", "y"])
            del self.Connector
            self.Parent = Book()
            self.connected = False
            self.source = ""
            self.selection = ""
            self.options = (
                '<OriginStorage><CSV/><Settings><heading>0</heading>'
                '</Settings></OriginStorage>'
            )
            self.refreshes = 0

        def DoMethod(self, name, argument):
            if name == "DC.Import":
                self.refreshes += 1
            return 1

        def Execute(self, script):
            if "wbook.dc.add" in script:
                self.connected = True
                self.Parent.connector_type = "CSV_Connector"
            elif "wbook.dc.remove" in script:
                self.connected = False
            return 1

        def GetNumProp(self, name):
            return 1 if name == "HasDC" and self.connected else 0

        def GetStrProp(self, name):
            return {
                "DC.Source": self.source,
                "DC.Sel": self.selection,
                "DC.Optn": self.options,
            }.get(name, "")

        def SetStrProp(self, name, value):
            if name == "DC.Source":
                self.source = value
            elif name == "DC.Sel":
                self.selection = value
            elif name == "DC.Optn":
                self.options = value
            return 1

    app = ObjectApp()
    app.sheets["[Book1]Native"] = NativeSheet()
    controller = owned_controller(app)

    created = controller.manage_connector(
        action="create",
        worksheet_ref="[Book1]Native",
        source=str(source),
        connector_type="csv",
        selection="Data",
        has_header=True,
    )
    refreshed = controller.manage_connector(
        action="refresh", worksheet_ref="[Book1]Native"
    )
    disconnected = controller.manage_connector(
        action="disconnect", worksheet_ref="[Book1]Native", keep_data=True
    )

    assert created.success and created.data["interface"] == "labtalk_data_connector"
    assert created.data["selection"] == "Data"
    assert created.data["has_header"] is True
    assert "<heading>1</heading>" in app.sheets["[Book1]Native"].options
    assert refreshed.success and refreshed.data["refresh_count"] == 2
    assert disconnected.success and disconnected.data["connected"] is False


def test_controller_matrix_write_reads_back_exact_block():
    controller = owned_controller(ObjectApp())
    result = controller.manage_matrix(
        action="write",
        matrix_ref="[MBook1]MSheet1",
        values=[[1, 2], [3, 4]],
    )
    assert result.success is True
    assert result.data["readback_verified"] is True


def test_controller_creates_matrix_and_returns_actual_stable_ref():
    controller = owned_controller(ObjectApp())

    result = controller.manage_matrix(action="create", matrix_ref="LiveMatrix")

    assert result.success is True
    assert result.data["matrix_ref"] == "[MBook1]MSheet1"
    assert result.data["requested_ref"] == "LiveMatrix"
    assert result.data["verified"] is True


def test_controller_uses_first_matrix_object_for_real_com_shape():
    app = ObjectApp()

    class TransposedComMatrix(Matrix):
        def GetData(self, r1=0, c1=0, r2=-1, c2=-1):
            return tuple(tuple(item) for item in zip(*self.data, strict=True))

    class NativeMatrixSheet:
        def __init__(self, matrix_object):
            self.MatrixObjects = Collection([matrix_object])

    app.matrix = NativeMatrixSheet(TransposedComMatrix())
    controller = owned_controller(app)

    written = controller.manage_matrix(
        action="write",
        matrix_ref="[MBook1]MSheet1",
        values=[[1, 2], [3, 4]],
    )
    read = controller.manage_matrix(
        action="read", matrix_ref="[MBook1]MSheet1"
    )

    assert written.success is True
    assert written.data["readback_verified"] is True
    assert read.data["values"] == [[1.0, 2.0], [3.0, 4.0]]


def test_controller_image_import_and_export_verify_artifact(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(b"input")
    target = tmp_path / "target.png"
    controller = owned_controller(ObjectApp())
    imported = controller.manage_image(action="import", image_ref="Image1", path=str(source))
    exported = controller.manage_image(action="export", image_ref="Image1", path=str(target))
    assert imported.success and imported.data["source"] == str(source.resolve())
    assert exported.success and target.stat().st_size > 0


def test_controller_creates_image_page_through_com_collection():
    controller = owned_controller(ObjectApp())

    result = controller.manage_image(action="create", image_ref="LiveImage")

    assert result.success is True
    assert result.data["image_ref"] == "Image1"
    assert result.data["requested_ref"] == "LiveImage"


class LegacySheet(Sheet):
    """Origin 9.8 may truncate a column at the end of Worksheet.SetData."""

    def __init__(self):
        super().__init__([[1, 10], [2, 20], [3, 30], [4, 40]], ["x", "y"])
        self.writes = []

    def SetData(self, values, row, column):
        self.writes.append((values, row, column))
        for index, target_row in enumerate(self.data[row:]):
            target_row[column] = values[index][0] if index < len(values) else None
        return True

    def GetData(self, r1, c1, r2, c2, data_format):
        rows = super().GetData(r1, c1, r2, c2, data_format)
        return tuple(row[0] for row in rows) if c1 == c2 else rows


def test_partial_write_survives_legacy_truncation_and_flat_single_column_reads():
    app = ObjectApp()
    sheet = app.sheets["[Book1]Data"] = LegacySheet()
    ctrl = owned_controller(app)

    patch = ctrl.write_worksheet("[Book1]Data", [[100], [200]], column=1)
    assert patch.success, patch.to_dict()
    assert patch.data["preserved_cell_count"] == 2
    assert patch.data["surrounding_readback_verified"]
    assert sheet.writes == [([[100], [200], [30], [40]], 0, 1)]

    patch = ctrl.write_worksheet("[Book1]Data", [["NA"]], row=2, column=1)
    assert patch.success, patch.to_dict()
    assert patch.data["column_data_formats"] == [9]
    assert patch.data["preserved_cell_count"] == 3
    assert patch.data["range"] == [2, 1, 2, 1]
    assert ctrl.read_worksheet("[Book1]Data", c1=1, c2=1).data["values"] == [
        [100], [200], ["NA"], [40]
    ]
    assert [row[0] for row in sheet.data] == [1, 2, 3, 4]


def test_partial_write_rejects_incomplete_snapshot_before_any_mutation():
    app = ObjectApp()
    sheet = app.sheets["[Book1]Data"] = LegacySheet()
    sheet.GetData = lambda *args: (10, 20)
    result = owned_controller(app).write_worksheet("[Book1]Data", [["text"]], column=1)
    assert result.error_code == "WORKSHEET_SNAPSHOT_INCOMPLETE"
    assert sheet.writes == []
    assert sheet.Columns.Item(1).DataFormat == 0


def test_partial_write_detects_data_loss_outside_patch_even_for_small_currents():
    app = ObjectApp()
    sheet = app.sheets["[Book1]Data"] = LegacySheet()
    sheet.data[-1][1] = 3.1e-15

    def clear_tail_on_recalculation(script):
        sheet.data[-1][1] = 0.0
        return True

    app.Execute = clear_tail_on_recalculation
    result = owned_controller(app).write_worksheet("[Book1]Data", [[100], [200]], column=1)
    assert result.error_code == "WORKSHEET_WRITE_UNCONFIRMED"
    assert result.data["readback_verified"]
    assert not result.data["surrounding_readback_verified"]
    assert result.data["mismatches"][0]["row_offset"] == 3


@pytest.mark.parametrize("payload", [[], [[]], [[1, 2], [3]]])
def test_nonrectangular_write_never_pads_existing_data_with_blanks(payload):
    app = ObjectApp()
    sheet = app.sheets["[Book1]Data"] = LegacySheet()
    result = owned_controller(app).write_worksheet("[Book1]Data", payload)
    assert result.error_code == "INVALID_WORKSHEET_VALUES"
    assert sheet.writes == []


def test_transform_blocks_alias_of_the_source():
    app = ObjectApp()
    app.sheets["[Book1]Alias"] = app.sheets["[Book1]Data"]
    result = owned_controller(app).transform_worksheet(
        source_ref="[Book1]Data", destination_ref="[Book1]Alias", action="transpose"
    )
    assert result.error_code == "IN_PLACE_TRANSFORM_BLOCKED"
    assert app.sheets["[Book1]Data"].data == [["a", 2], ["b", 1]]


@pytest.mark.parametrize(
    ("action", "options", "labels", "rows", "formats"),
    [
        (
            "transpose",
            {},
            ["source_column", "row_0", "row_1"],
            [["id", "x", "y"], ["type", "A", "A"], ["n", 1, 2]],
            [1, 9, 9],
        ),
        (
            "pivot",
            {"index": "id", "columns": "type", "values": "n", "aggregation": "sum"},
            ["id", "A"],
            [["x", 1], ["y", 2]],
            [1, 0],
        ),
    ],
)
def test_materialized_text_sets_formats_before_writing_to_numeric_destination(
    action, options, labels, rows, formats
):
    class NumericDestination(Sheet):
        def SetData(self, values, row, column):
            self.formats_during_write = [item.DataFormat for item in self.Columns.items]
            return super().SetData(values, row, column)

    app = ObjectApp()
    app.sheets["[Book1]Data"] = Sheet([["x", "A", 1], ["y", "A", 2]], ["id", "type", "n"])
    destination = app.sheets["[Book1]Out"] = NumericDestination(
        [[0] * len(labels) for _ in range(6)], ["old"] * len(labels)
    )
    result = owned_controller(app).transform_worksheet(
        source_ref="[Book1]Data", destination_ref="[Book1]Out", action=action, options=options
    )
    assert result.success, result.to_dict()
    assert result.data["formats_verified"]
    assert result.data["dimension_verified"]
    assert destination.formats_during_write == formats
    assert [item.LongName for item in destination.Columns.items] == labels
    assert destination.data == rows
    assert destination.Rows == len(rows)


def test_transform_detects_silent_format_change_even_when_values_match():
    app = ObjectApp()
    destination = app.sheets["[Book1]Out"]
    write = destination.SetData

    def reset_format(*args):
        destination.Columns.Item(0).DataFormat = 0
        return write(*args)

    destination.SetData = reset_format
    result = owned_controller(app).transform_worksheet(
        source_ref="[Book1]Data", destination_ref="[Book1]Out", action="sort", options={"by": ["x"]}
    )
    assert result.error_code == "WORKSHEET_TRANSFORM_UNCONFIRMED"
    assert not result.data["formats_verified"]


def test_fill_missing_normalizes_origin_sentinel_before_pandas_transform():
    app = ObjectApp()
    app.sheets["[Book1]Data"].data[0][1] = -1.23456789e-300
    result = owned_controller(app).transform_worksheet(
        source_ref="[Book1]Data",
        destination_ref="[Book1]Out",
        action="fill_missing",
        options={"columns": ["x"], "strategy": "mean"},
    )
    assert result.success, result.to_dict()
    assert app.sheets["[Book1]Out"].data == [["a", 1], ["b", 1]]


@pytest.mark.parametrize("use_matrix_object", [True, False])
def test_non_square_matrix_patch_preserves_public_offsets_and_reads_full_shape(use_matrix_object):
    class OffsetMatrix:
        def __init__(self):
            self.data = [[0] * 9 for _ in range(6)]

        def SetData(self, values, first, second):
            row, col = (second, first) if use_matrix_object else (first, second)
            for index, item in enumerate(values):
                self.data[row + index][col:col + len(item)] = item
            return True

        def GetData(self):
            if use_matrix_object:
                return tuple(zip(*self.data, strict=True))
            return self.data

    app = ObjectApp()
    matrix = OffsetMatrix()
    app.matrix = SimpleNamespace(MatrixObjects=Collection([matrix])) if use_matrix_object else matrix
    ctrl = owned_controller(app)
    patch = [[1, 2, 3], [4, 5, 6]]
    written = ctrl.manage_matrix(
        action="write", matrix_ref="[MBook1]MSheet1", values=patch, row=3, column=4
    )
    assert written.success, written.to_dict()
    assert written.data["verified_range"] == [3, 4, 4, 6]
    assert written.data["full_shape"] == [6, 9]
    assert [item[4:7] for item in matrix.data[3:5]] == patch
    assert ctrl.manage_matrix(action="read", matrix_ref="[MBook1]MSheet1").data["values"] == matrix.data


def test_matrix_does_not_verify_null_patch_outside_readback():
    result = owned_controller(ObjectApp()).manage_matrix(
        action="write", matrix_ref="[MBook1]MSheet1", values=[[None]], row=4, column=3
    )
    assert result.error_code == "MATRIX_WRITE_UNCONFIRMED"
    assert "verified_range" not in result.data


def test_image_page_unsupported_before_any_origin_page_call():
    app = ObjectApp()
    app.Version = "9.8.0.200"
    app.FindImagePage = lambda ref: pytest.fail("legacy image interface accessed")
    result = owned_controller(app).manage_image(action="create", image_ref="MyImage")
    assert result.error_code == "IMAGE_PAGE_UNSUPPORTED_VERSION"
    assert result.data["minimum_origin"] == "9.85"
    assert app.ImagePages.Count == 0


def test_image_info_uses_image_layer_pixel_dimensions_instead_of_page_size():
    app = ObjectApp()
    layer = SimpleNamespace(
        GetNumProp={"img.width": 16.0, "img.height": 12.0}.__getitem__,
        GetStrProp={"img.path": "C:/data/input.png"}.__getitem__,
    )
    app.image.Width, app.image.Height = 0.2933, 0.02
    app.image.Layers = Collection([layer])
    info = owned_controller(app).manage_image(action="info", image_ref="Image1")
    assert info.success
    assert (info.data["width"], info.data["height"]) == (16, 12)
    assert info.data["source"] == "C:/data/input.png"


def test_image_export_and_delete_reject_noop_success(tmp_path):
    app = ObjectApp()
    app.image.Export = lambda path: True
    app.image.Delete = lambda: True
    path = tmp_path / "previous.png"
    path.write_bytes(b"old image")
    controller = owned_controller(app)
    export = controller.manage_image(action="export", image_ref="Image1", path=str(path), overwrite=True)
    assert export.error_code == "IMAGE_EXPORT_UNCONFIRMED"
    assert path.read_bytes() == b"old image"
    assert controller.manage_image(action="delete", image_ref="Image1").error_code == "IMAGE_DELETE_UNCONFIRMED"


def test_matrix_transform_checks_values_instead_of_only_execute_return():
    app = ObjectApp()
    app.matrix.data = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    controller = owned_controller(app)
    kwargs = dict(action="transform", matrix_ref="[MBook1]MSheet1", operation="transpose")
    assert controller.manage_matrix(**kwargs).error_code == "MATRIX_TRANSFORM_UNCONFIRMED"

    def transpose(script):
        app.matrix.data = [[1.0, 4.0], [2.0, 5.0], [3.0, 6.0]]
        return True

    app.matrix.Execute = transpose
    result = controller.manage_matrix(**kwargs)
    assert result.success and result.data["readback_verified"]
    assert result.data["shape"] == [3, 2]
