"""Project Explorer and Notes operations."""

from __future__ import annotations

from uuid import uuid4

from ..contracts import Artifact, ResultEnvelope
from ..objects.project import ProjectObjectError, build_folder_plan, build_note_plan
from ..objects.validation import ObjectPlanError
from .project_support import (
    collection_items as _collection_items,
    ensure_root_folder as _ensure_root_folder,
    find_collection_item as _find_collection_item,
    labtalk_quote as _labtalk_quote,
    project_path_parts as _project_path_parts,
    resolve_root_folder as _resolve_root_folder,
    safe_attr as _safe_attr,
    safe_call as _safe_call,
)
from .runtime import OriginRuntime, _serialized_operation


class ProjectObjectOperations(OriginRuntime):
    @_serialized_operation
    def manage_project_folder(
        self,
        *,
        action: str,
        path: str,
        destination: str | None = None,
        confirm_recursive: bool = False,
    ) -> ResultEnvelope:
        if action != "list":
            guard = self._guard_mutation()
            if guard:
                return guard
        try:
            plan = build_folder_plan(
                action=action,
                path=path,
                destination=destination,
                confirm_recursive=confirm_recursive,
            )
        except ProjectObjectError as exc:
            return ResultEnvelope.fail(exc.code, str(exc))

        def execute() -> ResultEnvelope:
            app = self._require_app()
            folders = _safe_attr(app, "ProjectFolders")
            if folders is None:
                root = _safe_attr(app, "RootFolder")
                if root is None:
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_INTERFACE_UNAVAILABLE",
                        "This Origin version exposes neither ProjectFolders nor RootFolder",
                    )
                if plan.action == "list":
                    folder = _resolve_root_folder(root, plan.path)
                    if folder is None:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_NOT_FOUND",
                            f"Project Folder not found: {plan.path}",
                        )
                    prefix = plan.path.rstrip("/")
                    children = [
                        f"{prefix}/{_safe_attr(child, 'Name', '')}"
                        for child in _collection_items(_safe_attr(folder, "Folders"))
                    ]
                    return ResultEnvelope.ok(
                        {"action": "list", "path": plan.path, "children": children}
                    )
                if plan.destination and _resolve_root_folder(root, plan.destination) is not None:
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_EXISTS", f"Destination already exists: {plan.destination}"
                    )
                if plan.action == "create":
                    folder = _ensure_root_folder(root, plan.path)
                    verified = folder is not None
                elif plan.action == "rename":
                    folder = _resolve_root_folder(root, plan.path)
                    source_parent = "/" + "/".join(_project_path_parts(plan.path)[:-1])
                    destination_parent = "/" + "/".join(
                        _project_path_parts(plan.destination or "")[:-1]
                    )
                    if folder is None:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_NOT_FOUND",
                            f"Project Folder not found: {plan.path}",
                        )
                    if source_parent.rstrip("/") != destination_parent.rstrip("/"):
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_MOVE_UNAVAILABLE",
                            "RootFolder COM supports rename only within the current parent",
                        )
                    new_name = _project_path_parts(plan.destination or "")[-1]
                    folder.Name = new_name
                    try:
                        folder.LongName = new_name
                    except Exception:
                        pass
                    verified = (
                        _resolve_root_folder(root, plan.destination or "") is not None
                        and _resolve_root_folder(root, plan.path) is None
                    )
                elif plan.action == "move":
                    source_parts = _project_path_parts(plan.path)
                    destination_parts = _project_path_parts(plan.destination or "")
                    if not source_parts or not destination_parts:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_ACTION_INVALID",
                            "folder move requires non-root source and destination",
                        )
                    if source_parts[-1] != destination_parts[-1]:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_MOVE_RENAME_UNSUPPORTED",
                            "Folder move must preserve the folder name; use rename as a separate verified operation",
                        )
                    if _resolve_root_folder(root, plan.path) is None:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_NOT_FOUND",
                            f"Project Folder not found: {plan.path}",
                        )
                    destination_parent = "/" + "/".join(destination_parts[:-1])
                    if _resolve_root_folder(root, destination_parent) is None:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_DESTINATION_NOT_FOUND",
                            f"Destination parent folder not found: {destination_parent}",
                        )
                    source_parent = "/" + "/".join(source_parts[:-1])
                    state_variable = f"__codex_folder_{uuid4().hex[:8]}"
                    app.Execute(
                        f"string {state_variable}$; "
                        f"pe_path path:={state_variable}$ type:=0 active:=1;"
                    )
                    previous_path = str(_safe_call(app, "LTStr", state_variable, default="") or "")
                    try:
                        activated = app.Execute(f"pe_cd path:={_labtalk_quote(source_parent)};")
                        if activated in (False, 0):
                            return ResultEnvelope.fail(
                                "PROJECT_FOLDER_ACTION_REJECTED",
                                "Could not activate the source parent",
                            )
                        moved = app.Execute(
                            f"pe_move move:={_labtalk_quote(source_parts[-1])} "
                            f"path:={_labtalk_quote(destination_parent)};"
                        )
                    finally:
                        if previous_path:
                            app.Execute(f"pe_cd path:={_labtalk_quote(previous_path)};")
                    if moved in (False, 0):
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_ACTION_REJECTED",
                            "Origin rejected the Project Explorer folder move",
                        )
                    verified = (
                        _resolve_root_folder(root, plan.path) is None
                        and _resolve_root_folder(root, plan.destination or "") is not None
                    )
                else:
                    folder = _resolve_root_folder(root, plan.path)
                    if folder is None:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_NOT_FOUND",
                            f"Project Folder not found: {plan.path}",
                        )
                    children = _collection_items(_safe_attr(folder, "Folders"))
                    pages = _collection_items(_safe_attr(folder, "PageBases"))
                    if (children or pages) and not plan.confirm_recursive:
                        return ResultEnvelope.fail(
                            "PROJECT_FOLDER_NOT_EMPTY",
                            "Non-empty folder deletion requires confirm_recursive=true",
                        )
                    destroy = getattr(folder, "Destroy", None)
                    if callable(destroy):
                        try:
                            destroy()
                        except Exception:
                            pass
                    verified = (
                        _resolve_root_folder(_safe_attr(app, "RootFolder"), plan.path) is None
                    )
                    if not verified:
                        result = app.Execute(
                            f"pe_rmdir folder:={_labtalk_quote(plan.path)} folpromt:=0 pgpromt:=0;"
                        )
                        if result is False or result == 0:
                            return ResultEnvelope.fail(
                                "PROJECT_FOLDER_ACTION_REJECTED",
                                "Origin rejected folder deletion through pe_rmdir",
                            )
                        verified = (
                            _resolve_root_folder(_safe_attr(app, "RootFolder"), plan.path) is None
                        )
                data = {
                    "action": plan.action,
                    "path": plan.path,
                    "destination": plan.destination,
                    "verified": verified,
                    "interface": (
                        "root_folder_labtalk_fallback"
                        if plan.action in {"move", "delete"}
                        else "root_folder_com"
                    ),
                }
                if not verified:
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_ACTION_UNCONFIRMED",
                        "RootFolder state did not confirm the requested action",
                        data=data,
                    )
                return ResultEnvelope.ok(data)

            def exists(value: str) -> bool:
                return bool(folders.Exists(value))

            if plan.action == "list":
                children = _safe_call(folders, "List", plan.path, default=None)
                if children is None:
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_LIST_UNAVAILABLE", "ProjectFolders.List is unavailable"
                    )
                return ResultEnvelope.ok(
                    {"action": "list", "path": plan.path, "children": list(children)}
                )
            if plan.action == "create":
                result = folders.Create(plan.path)
                verified = exists(plan.path)
            elif plan.action in {"move", "rename"}:
                if plan.destination and exists(plan.destination):
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_EXISTS", f"Destination already exists: {plan.destination}"
                    )
                result = folders.Move(plan.path, plan.destination)
                verified = bool(
                    plan.destination and exists(plan.destination) and not exists(plan.path)
                )
            else:
                children = list(folders.List(plan.path))
                if children and not plan.confirm_recursive:
                    return ResultEnvelope.fail(
                        "PROJECT_FOLDER_NOT_EMPTY",
                        "Non-empty folder deletion requires confirm_recursive=true",
                        data={"children": children},
                    )
                result = folders.Delete(plan.path, plan.confirm_recursive)
                verified = not exists(plan.path)
            if result is False or result == 0:
                return ResultEnvelope.fail(
                    "PROJECT_FOLDER_ACTION_REJECTED",
                    f"Origin rejected folder {plan.action}",
                )
            data = {
                "action": plan.action,
                "path": plan.path,
                "destination": plan.destination,
                "verified": verified,
            }
            if not verified:
                return ResultEnvelope.fail(
                    "PROJECT_FOLDER_ACTION_UNCONFIRMED",
                    "Project Folder state did not confirm the requested action",
                    data=data,
                )
            return ResultEnvelope.ok(data)

        return self._submit(
            execute,
            retryable=plan.action == "list",
            stage=f"project_folder_{plan.action}",
        )

    @_serialized_operation
    def manage_note(
        self,
        *,
        action: str,
        note_ref: str,
        text: str | None = None,
        format: str = "text",
        path: str | None = None,
        overwrite: bool = False,
    ) -> ResultEnvelope:
        if action not in {"info", "export"}:
            guard = self._guard_mutation()
            if guard:
                return guard
        try:
            plan = build_note_plan(
                action=action,
                note_ref=note_ref,
                text=text,
                format=format,
                path=path,
                overwrite=overwrite,
            )
        except (ProjectObjectError, ObjectPlanError) as exc:
            return ResultEnvelope.fail(getattr(exc, "code", "PROJECT_OBJECT_INVALID"), str(exc))

        def execute() -> ResultEnvelope:
            app = self._require_app()
            note = _safe_call(app, "FindNotePage", plan.note_ref, default=None)
            notes = _safe_attr(app, "Notes")
            if note is None:
                note = _find_collection_item(notes, plan.note_ref)
            if plan.action == "create":
                if note is not None:
                    return ResultEnvelope.fail(
                        "NOTE_ALREADY_EXISTS", f"Note already exists: {plan.note_ref}"
                    )
                note = _safe_call(app, "CreateNotePage", plan.note_ref, default=None)
                if note is None and notes is not None and callable(getattr(notes, "Add", None)):
                    note = notes.Add()
                    if note is not None:
                        try:
                            note.LongName = plan.note_ref
                        except Exception:
                            pass
            if note is None:
                return ResultEnvelope.fail("NOTE_NOT_FOUND", f"Note not found: {plan.note_ref}")
            actual_note_ref = str(_safe_attr(note, "Name", plan.note_ref))
            artifacts: list[Artifact] = []
            interface = "note_com"
            if plan.action in {"create", "write"}:
                note.Text = plan.text
                try:
                    note.Format = plan.format
                except Exception:
                    pass
                if str(_safe_attr(note, "Text", "")) != plan.text:
                    return ResultEnvelope.fail(
                        "NOTE_WRITE_UNCONFIRMED", "Note text readback did not match"
                    )
            elif plan.action == "export":
                export = getattr(note, "Export", None)
                before_signature = (
                    (plan.path.stat().st_size, plan.path.stat().st_mtime_ns)
                    if plan.path and plan.path.is_file()
                    else None
                )
                if callable(export):
                    result = export(str(plan.path), plan.format)
                elif plan.format == "text":
                    result = app.Execute(
                        f"save -n {_labtalk_quote(actual_note_ref)} "
                        f"{_labtalk_quote(str(plan.path))};"
                    )
                    interface = "labtalk_save_note"
                else:
                    result = app.Execute(
                        f"win -a {_labtalk_quote(actual_note_ref)}; "
                        f"note.ExportHTML({_labtalk_quote(str(plan.path))});"
                    )
                    interface = "labtalk_note_html"
                if (
                    result is False
                    or result == 0
                    or not plan.path
                    or not plan.path.is_file()
                    or plan.path.stat().st_size == 0
                ):
                    return ResultEnvelope.fail(
                        "NOTE_EXPORT_UNCONFIRMED", "Note export artifact is missing or empty"
                    )
                after_signature = (plan.path.stat().st_size, plan.path.stat().st_mtime_ns)
                if before_signature is not None and after_signature == before_signature:
                    return ResultEnvelope.fail(
                        "NOTE_EXPORT_UNCONFIRMED",
                        "Note export did not change the existing target artifact",
                    )
                artifacts.append(Artifact(str(plan.path), "origin_note"))
            elif plan.action == "delete":
                delete = getattr(note, "Delete", None)
                if callable(delete):
                    result = delete()
                else:
                    result = app.Execute(f"window -cn {_labtalk_quote(actual_note_ref)};")
                    interface = "labtalk_window_cn"
                if result is False or result == 0:
                    return ResultEnvelope.fail(
                        "NOTE_DELETE_REJECTED", "Origin rejected Note deletion"
                    )
                remaining = _safe_call(app, "FindNotePage", actual_note_ref, default=None)
                if remaining is None:
                    remaining = _find_collection_item(_safe_attr(app, "Notes"), actual_note_ref)
                if remaining is not None:
                    return ResultEnvelope.fail(
                        "NOTE_DELETE_UNCONFIRMED",
                        "Origin accepted Note deletion but the Note still exists",
                    )
            return ResultEnvelope.ok(
                {
                    "action": plan.action,
                    "requested_ref": plan.note_ref,
                    "note_ref": actual_note_ref,
                    "text": str(_safe_attr(note, "Text", "")) if plan.action != "delete" else None,
                    "format": str(_safe_attr(note, "Format", plan.format)),
                    "path": str(plan.path) if plan.path else None,
                    "interface": interface,
                },
                artifacts=artifacts,
            )

        return self._submit(
            execute,
            retryable=plan.action == "info",
            stage=f"note_{plan.action}",
        )
