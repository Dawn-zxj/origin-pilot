"""Matrix and Image Page adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..contracts import Artifact, ResultEnvelope
from ..objects.images import build_image_plan
from ..objects.matrices import build_matrix_plan
from ..objects.validation import ObjectPlanError
from ..services.worksheets import table_from_com_value
from .project_support import (
    collection_items,
    find_collection_item,
    labtalk_quote,
    safe_attr,
    safe_call,
)
from .runtime import OriginRuntime, _serialized_operation
from .versions import _origin_version_at_least
from .worksheet_support import (
    matrix_mismatches,
    normalize_cell,
)


def _image_properties(page: Any) -> tuple[int | None, int | None, str | None]:
    # On 10.1, page dimensions can describe the window. Read actual pixels
    # from the image layer so another active page cannot affect the result.
    layers = safe_attr(page, "Layers")
    if layers is not None:
        layer = layers.Item(0)
        width = layer.GetNumProp("img.width")
        height = layer.GetNumProp("img.height")
        source = layer.GetStrProp("img.path")
    else:
        width = safe_attr(page, "Width")
        height = safe_attr(page, "Height")
        source = safe_attr(page, "Source")
    return (
        int(width) if width and width > 0 else None,
        int(height) if height and height > 0 else None,
        str(source) if source else None,
    )


def _matrix_data_object(matrix_sheet: Any) -> Any:
    for collection_name in ("MatrixObjects", "DataObjectBases"):
        objects = collection_items(safe_attr(matrix_sheet, collection_name))
        if objects:
            return objects[0]
    return matrix_sheet


def _normalize_matrix_object_table(value: Any, *, column_major_bridge: bool) -> list[list[Any]]:
    table = table_from_com_value(value)
    if column_major_bridge and table:
        table = [list(row) for row in zip(*table, strict=True)]
    return [[normalize_cell(cell) for cell in row] for row in table]


def _transformed_matrix(values: list[list[Any]], operation: str) -> list[list[Any]]:
    if operation == "flip_horizontal":
        return [row[::-1] for row in values]
    if operation == "flip_vertical":
        return values[::-1]
    source = values[::-1] if operation == "rotate_90" else values
    return [list(row) for row in zip(*source, strict=True)]


class MatrixImageOperations(OriginRuntime):
    @_serialized_operation
    def manage_matrix(
        self,
        *,
        action: str,
        matrix_ref: str,
        values: list[list[Any]] | None = None,
        row: int = 0,
        column: int = 0,
        operation: str | None = None,
    ) -> ResultEnvelope:
        if action != "read":
            guard = self._guard_mutation()
            if guard:
                return guard
        try:
            plan = build_matrix_plan(
                action=action,
                matrix_ref=matrix_ref,
                values=values,
                row=row,
                column=column,
                operation=operation,
            )
        except (TypeError, ValueError, OverflowError) as exc:
            return ResultEnvelope.fail(ObjectPlanError.code, str(exc))

        def execute() -> ResultEnvelope:
            app = self._require_app()
            if plan.action == "create":
                pages = safe_attr(app, "MatrixPages")
                if pages is None or not callable(getattr(pages, "Add", None)):
                    return ResultEnvelope.fail(
                        "MATRIX_CREATE_UNAVAILABLE",
                        "Origin does not expose MatrixPages.Add through COM",
                    )
                before_count = int(safe_attr(pages, "Count", 0) or 0)
                page = pages.Add()
                if page is None:
                    return ResultEnvelope.fail(
                        "MATRIX_CREATE_UNCONFIRMED", "MatrixPages.Add returned no page"
                    )
                try:
                    page.LongName = plan.matrix_ref
                except Exception:
                    pass
                layers = safe_attr(page, "Layers")
                layer_items = collection_items(layers)
                after_count = int(safe_attr(pages, "Count", 0) or 0)
                if after_count != before_count + 1 or not layer_items:
                    return ResultEnvelope.fail(
                        "MATRIX_CREATE_UNCONFIRMED",
                        "Matrix page or first matrix sheet was not created",
                    )
                layer = layer_items[0]
                actual_ref = f"[{safe_attr(page, 'Name', '')}]{safe_attr(layer, 'Name', '')}"
                matrix_sheet = safe_call(app, "FindMatrixSheet", actual_ref, default=None)
                matrix_objects = safe_attr(matrix_sheet, "MatrixObjects")
                if (
                    matrix_objects is not None
                    and int(safe_attr(matrix_objects, "Count", 0) or 0) == 0
                    and callable(getattr(matrix_objects, "Add", None))
                ):
                    matrix_objects.Add()
                data_object = _matrix_data_object(matrix_sheet)
                if matrix_sheet is None or not all(
                    callable(getattr(data_object, method, None))
                    for method in ("SetData", "GetData")
                ):
                    return ResultEnvelope.fail(
                        "MATRIX_CREATE_UNCONFIRMED",
                        "Matrix page was created without a writable matrix object",
                    )
                return ResultEnvelope.ok(
                    {
                        "action": "create",
                        "requested_ref": plan.matrix_ref,
                        "matrix_ref": actual_ref,
                        "page_name": str(safe_attr(page, "Name", "")),
                        "sheet_name": str(safe_attr(layer, "Name", "")),
                        "verified": True,
                    }
                )
            matrix = safe_call(app, "FindMatrixSheet", plan.matrix_ref, default=None)
            if matrix is None:
                return ResultEnvelope.fail(
                    "MATRIX_NOT_FOUND", f"Matrix sheet not found: {plan.matrix_ref}"
                )
            matrix_object = _matrix_data_object(matrix)
            column_major_bridge = matrix_object is not matrix

            def read_data() -> list[list[Any]]:
                # Origin 9.8 MatrixObject may ignore ranged GetData arguments.
                return _normalize_matrix_object_table(
                    matrix_object.GetData(), column_major_bridge=column_major_bridge
                )

            if plan.action == "write":
                block = [list(item) for item in plan.values or ()]
                # MatrixObject and MatrixSheet expose different offset orders.
                offsets = (
                    (plan.column, plan.row) if column_major_bridge else (plan.row, plan.column)
                )
                result = matrix_object.SetData(block, *offsets)
                if result is False or result == 0:
                    return ResultEnvelope.fail(
                        "MATRIX_WRITE_REJECTED", "Origin rejected Matrix.SetData"
                    )
            if plan.action in {"read", "write"}:
                data = read_data()
                shape = [len(data), len(data[0]) if data else 0]
                if plan.action == "read":
                    return ResultEnvelope.ok(
                        {
                            "action": "read",
                            "matrix_ref": plan.matrix_ref,
                            "values": data,
                            "shape": shape,
                        }
                    )
                rows, cols = plan.shape
                readback = [
                    item[plan.column : plan.column + cols]
                    for item in data[plan.row : plan.row + rows]
                ]
                mismatches = matrix_mismatches(block, readback)
                details = {
                    "action": "write",
                    "matrix_ref": plan.matrix_ref,
                    "shape": list(plan.shape),
                    "expected_range": list(plan.expected_range),
                    "full_shape": shape,
                    "readback_verified": not mismatches,
                }
                if mismatches:
                    return ResultEnvelope.fail(
                        "MATRIX_WRITE_UNCONFIRMED",
                        "Matrix readback did not match",
                        data={**details, "mismatches": mismatches},
                    )
                return ResultEnvelope.ok({**details, "verified_range": list(plan.expected_range)})
            if plan.action == "transform":
                expected = _transformed_matrix(read_data(), plan.operation)
                result = matrix.Execute(plan.command)
                if result == 0:
                    return ResultEnvelope.fail(
                        "MATRIX_TRANSFORM_REJECTED", "Origin rejected matrix transform"
                    )
                actual = read_data()
                shape = [len(actual), len(actual[0]) if actual else 0]
                if not expected or actual != expected:
                    return ResultEnvelope.fail(
                        "MATRIX_TRANSFORM_UNCONFIRMED",
                        "Matrix values or dimensions did not match the requested transform",
                        data={"operation": plan.operation, "shape": shape},
                    )
                return ResultEnvelope.ok(
                    {
                        "action": "transform",
                        "matrix_ref": plan.matrix_ref,
                        "operation": plan.operation,
                        "shape": shape,
                        "readback_verified": True,
                    }
                )
            return ResultEnvelope.fail("MATRIX_ACTION_UNSUPPORTED", plan.action)

        return self._submit(execute, retryable=plan.action == "read", stage=f"matrix_{plan.action}")

    @_serialized_operation
    def manage_image(
        self,
        *,
        action: str,
        image_ref: str,
        path: str | None = None,
        overwrite: bool = False,
    ) -> ResultEnvelope:
        if action != "info":
            guard = self._guard_mutation()
            if guard:
                return guard
        try:
            plan = build_image_plan(
                action=action,
                image_ref=image_ref,
                path=path,
                overwrite=overwrite,
            )
        except ObjectPlanError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def execute() -> ResultEnvelope:
            app = self._require_app()
            detected_version = str(self._origin_version or safe_attr(app, "Version", "") or "")
            if detected_version and not _origin_version_at_least(detected_version, (9, 85)):
                return ResultEnvelope.fail(
                    "IMAGE_PAGE_UNSUPPORTED_VERSION",
                    "Image Pages require Origin 2021b (9.85) or newer",
                    data={
                        "detected_origin": detected_version,
                        "minimum_origin": "9.85",
                        "fallback_attempted": False,
                    },
                )
            pages = safe_attr(app, "ImagePages")
            page = find_collection_item(pages, plan.image_ref)
            if page is None:
                page = safe_call(app, "FindImagePage", plan.image_ref, default=None)
            if plan.action == "create":
                if page is not None:
                    return ResultEnvelope.fail(
                        "IMAGE_PAGE_ALREADY_EXISTS",
                        f"Image Page already exists: {plan.image_ref}",
                    )
                if pages is None or not callable(getattr(pages, "Add", None)):
                    return ResultEnvelope.fail(
                        "IMAGE_COM_INTERFACE_UNAVAILABLE",
                        "This supported Origin version does not expose ImagePages.Add through COM",
                    )
                before_count = int(safe_attr(pages, "Count", 0) or 0)
                page = pages.Add()
                if page is None:
                    return ResultEnvelope.fail(
                        "IMAGE_CREATE_UNCONFIRMED", "ImagePages.Add returned no page"
                    )
                try:
                    page.LongName = plan.image_ref
                except Exception:
                    pass
                if int(safe_attr(pages, "Count", 0) or 0) != before_count + 1:
                    return ResultEnvelope.fail(
                        "IMAGE_CREATE_UNCONFIRMED", "ImagePages count did not increase"
                    )
                return ResultEnvelope.ok(
                    {
                        "action": "create",
                        "requested_ref": plan.image_ref,
                        "image_ref": str(safe_attr(page, "Name", "")),
                        "long_name": str(safe_attr(page, "LongName", "")),
                        "verified": True,
                    }
                )
            if page is None:
                return ResultEnvelope.fail(
                    "IMAGE_PAGE_NOT_FOUND", f"Image Page not found: {plan.image_ref}"
                )
            artifacts: list[Artifact] = []
            if plan.action == "import":
                importer = getattr(page, "Import", None)
                if callable(importer):
                    result = importer(str(plan.path))
                else:
                    result = page.Execute(f"img.Load({labtalk_quote(str(plan.path))})")
            elif plan.action == "export":
                before = plan.path.stat() if plan.path.is_file() else None
                exporter = getattr(page, "Export", None)
                if callable(exporter):
                    result = exporter(str(plan.path))
                else:
                    result = page.Preview(str(plan.path))
            elif plan.action == "delete":
                delete = getattr(page, "Delete", None) or getattr(page, "Destroy", None)
                if not callable(delete):
                    return ResultEnvelope.fail(
                        "IMAGE_DELETE_UNAVAILABLE", "Image Page does not expose Delete"
                    )
                result = delete()
            else:
                result = True
            if result is False or result == 0:
                return ResultEnvelope.fail(
                    "IMAGE_ACTION_REJECTED", f"Origin rejected image {plan.action}"
                )
            if plan.action == "export":
                after = plan.path.stat() if plan.path.is_file() else None
                if (
                    not after
                    or not after.st_size
                    or (
                        before
                        and (before.st_size, before.st_mtime_ns)
                        == (after.st_size, after.st_mtime_ns)
                    )
                ):
                    return ResultEnvelope.fail(
                        "IMAGE_EXPORT_UNCONFIRMED",
                        "Image export artifact is missing, empty or unchanged",
                    )
                artifacts.append(Artifact(str(plan.path), "origin_image"))
            if plan.action == "delete":
                if (
                    find_collection_item(pages, plan.image_ref) is not None
                    or safe_call(app, "FindImagePage", plan.image_ref, default=None) is not None
                ):
                    return ResultEnvelope.fail(
                        "IMAGE_DELETE_UNCONFIRMED", "Image page still exists after deletion"
                    )
                return ResultEnvelope.ok({"action": "delete", "image_ref": plan.image_ref})
            width, height, source_value = _image_properties(page)
            if plan.action == "import":
                if not (width and height) or (
                    source_value and Path(source_value).resolve() != plan.path
                ):
                    return ResultEnvelope.fail(
                        "IMAGE_IMPORT_UNCONFIRMED",
                        "Image source or dimensions could not be confirmed",
                        data={"source": source_value, "width": width, "height": height},
                    )
                source_value = str(plan.path)
            return ResultEnvelope.ok(
                {
                    "action": plan.action,
                    "image_ref": plan.image_ref,
                    "source": source_value,
                    "width": width,
                    "height": height,
                    "path": str(plan.path) if plan.path else None,
                    "artifact_verified": plan.action != "export" or bool(artifacts),
                },
                artifacts=artifacts,
            )

        return self._submit(execute, retryable=plan.action == "info", stage=f"image_{plan.action}")
