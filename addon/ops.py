# SPDX-License-Identifier: GPL-3.0-or-later
"""Operators for manual refresh, row selection, viewport focus, and UTF-8 BOM CSV export."""

import csv
import os

import bpy
from bpy.props import IntProperty, StringProperty
from bpy_extras.io_utils import ExportHelper

from . import counting, props
from .translations import TRANSLATION_CONTEXT, iface as iface_

STATUS_LABELS = {
    counting.STATUS_NONE: "",
    counting.STATUS_OK: "OK",
    counting.STATUS_WARNING: "Warning",
    counting.STATUS_OVER: "Over",
    counting.STATUS_UNEVALUATED: "Unevaluated",
    counting.STATUS_INCOMPLETE: "Incomplete",
    counting.STATUS_COUNT_ERROR: "Cannot count",
}

SCOPE_LABELS = {
    counting.SCOPE_VISIBLE: "Visible",
    counting.SCOPE_SELECTED: "Selected",
    counting.SCOPE_SCENE: "Entire Scene",
    counting.SCOPE_COLLECTION: "Collection",
}


def find_view3d(context):
    if context.area and context.area.type == "VIEW_3D":
        area = context.area
    else:
        screen = context.screen
        area = (
            next((a for a in screen.areas if a.type == "VIEW_3D"), None)
            if screen
            else None
        )
    if area is None:
        return None, None
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    return area, region


def _can_use_current_list(context) -> bool:
    wm = getattr(context, "window_manager", None)
    if wm is None or not hasattr(wm, "epc_state"):
        return False
    return not props.is_state_stale(context, wm_state=wm.epc_state)


def _row_identity(row) -> counting.ObjectIdentity:
    return counting.ObjectIdentity(
        name=row.object_name,
        name_full=row.object_name_full,
        library_path=row.library_path,
        is_linked=row.is_linked,
        session_uid=row.object_session_uid,
        strict_library=True,
    )


def _row_fallback_identity(row) -> counting.ObjectIdentity:
    return counting.ObjectIdentity(
        name=row.fallback_object_name,
        name_full=row.fallback_object_name_full,
        library_path=row.fallback_library_path,
        is_linked=row.fallback_is_linked,
        session_uid=row.fallback_session_uid,
        strict_library=True,
    )


def _resolve_row_selection(operator, context, index_arg: int):
    """Validate mode, freshness, row index, and target selectability without mutating selection on failure."""
    wm_state = context.window_manager.epc_state
    if props.is_state_stale(context, wm_state=wm_state):
        operator.report(
            {"WARNING"},
            iface_("Counts are outdated for the current scene or view layer"),
        )
        return None, -1, False

    if context.mode != "OBJECT":
        operator.report({"WARNING"}, iface_("Switch to Object Mode to change selection"))
        return None, -1, False

    idx = index_arg if index_arg >= 0 else wm_state.active_index
    if not (0 <= idx < len(wm_state.rows)):
        operator.report({"WARNING"}, iface_("No row selected"))
        return None, -1, False

    row = wm_state.rows[idx]
    target, reason_tpl = counting.check_object_selectable(
        _row_identity(row),
        context.scene,
        context.view_layer,
    )
    used_fallback = False
    if target is None and (row.fallback_object_name or row.fallback_session_uid != 0):
        fb_target, _ = counting.check_object_selectable(
            _row_fallback_identity(row),
            context.scene,
            context.view_layer,
        )
        if fb_target is not None:
            target = fb_target
            used_fallback = True

    if target is None:
        label_name = row.object_name_full or row.object_name
        operator.report({"WARNING"}, iface_(reason_tpl).format(name=label_name))
        return None, -1, False

    return target, idx, used_fallback


def _apply_selection(operator, context, target) -> bool:
    vl = context.view_layer
    target.select_set(True, view_layer=vl)
    if not target.select_get(view_layer=vl):
        label_name = getattr(target, "name_full", target.name)
        operator.report(
            {"WARNING"},
            iface_("Object '{name}' cannot be selected").format(name=label_name),
        )
        return False
    target_ptr = target.as_pointer()
    for obj in list(counting.iter_view_layer_objects(vl)):
        if obj.as_pointer() != target_ptr and obj.select_get(view_layer=vl):
            obj.select_set(False, view_layer=vl)
    vl.objects.active = target
    return True


class EPC_OT_refresh(bpy.types.Operator):
    bl_idname = "epc.refresh"
    bl_label = "Refresh"
    bl_description = "Recount polygon statistics now"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = set()

    def execute(self, context):
        settings = context.scene.epc_settings
        result = props.sync_wm_state(context=context, is_auto=False)
        if settings.scope == counting.SCOPE_COLLECTION and settings.target_collection is None:
            self.report({"WARNING"}, iface_("Select a collection to count"))
            return {"FINISHED"}
        if result is not None:
            self.report(
                {"INFO"},
                iface_("Counted {count} objects ({tris} triangles)").format(
                    count=result.object_count,
                    tris=f"{result.total_tris:,}",
                ),
            )
        return {"FINISHED"}


class EPC_OT_resume_auto(bpy.types.Operator):
    bl_idname = "epc.resume_auto"
    bl_label = "Resume Auto"
    bl_description = "Resume automatic updates after an automatic pause"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = set()

    def execute(self, context):
        context.window_manager.epc_state.auto_paused = False
        if not context.scene.epc_settings.auto_update:
            context.scene.epc_settings.auto_update = True
        else:
            props.sync_wm_state(context=context, is_auto=False)
        return {"FINISHED"}


class EPC_OT_select_object(bpy.types.Operator):
    bl_idname = "epc.select_object"
    bl_label = "Select"
    bl_description = "Select and activate the object on this row"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(
        name="Row Index",
        description="Row index in the polygon count list (-1 uses the active row)",
        translation_context=TRANSLATION_CONTEXT,
        default=-1,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return _can_use_current_list(context)

    def execute(self, context):
        target, idx, used_fallback = _resolve_row_selection(self, context, self.index)
        if target is None:
            return {"CANCELLED"}

        wm_state = context.window_manager.epc_state
        row = wm_state.rows[idx]
        source_name = row.object_name_full or row.object_name
        if not _apply_selection(self, context, target):
            return {"CANCELLED"}
        wm_state.active_index = idx

        if used_fallback:
            self.report(
                {"INFO"},
                iface_("Selected instancer '{instancer}' (source '{source}' is not selectable)").format(
                    instancer=getattr(target, "name_full", target.name),
                    source=source_name,
                ),
            )
        return {"FINISHED"}


class EPC_OT_focus_object(bpy.types.Operator):
    bl_idname = "epc.focus_object"
    bl_label = "Focus"
    bl_description = "Frame the selected row's object in the 3D Viewport"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(
        name="Row Index",
        description="Row index in the polygon count list (-1 uses the active row)",
        translation_context=TRANSLATION_CONTEXT,
        default=-1,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return _can_use_current_list(context)

    def execute(self, context):
        target, idx, used_fallback = _resolve_row_selection(self, context, self.index)
        if target is None:
            return {"CANCELLED"}

        area, region = find_view3d(context)
        if area is None or region is None:
            self.report({"WARNING"}, iface_("No 3D Viewport available to focus"))
            return {"CANCELLED"}

        wm_state = context.window_manager.epc_state
        row = wm_state.rows[idx]
        source_name = row.object_name_full or row.object_name
        if not _apply_selection(self, context, target):
            return {"CANCELLED"}
        wm_state.active_index = idx

        with context.temp_override(area=area, region=region):
            bpy.ops.view3d.view_selected()

        if used_fallback:
            self.report(
                {"INFO"},
                iface_("Selected instancer '{instancer}' (source '{source}' is not selectable)").format(
                    instancer=getattr(target, "name_full", target.name),
                    source=source_name,
                ),
            )
        return {"FINISHED"}


class EPC_OT_export_csv(bpy.types.Operator, ExportHelper):
    bl_idname = "epc.export_csv"
    bl_label = "Export CSV"
    bl_description = "Export the current polygon count list as a UTF-8 (BOM) CSV file"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = set()

    filename_ext = ".csv"
    filter_glob: StringProperty(default="*.csv", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return _can_use_current_list(context)

    def execute(self, context):
        wm_state = context.window_manager.epc_state
        if props.is_state_stale(context, wm_state=wm_state):
            self.report(
                {"WARNING"},
                iface_("Counts are outdated for the current scene or view layer"),
            )
            return {"CANCELLED"}
        if not wm_state.has_counted:
            props.sync_wm_state(context=context, is_auto=False)

        settings = context.scene.epc_settings
        scope_key = wm_state.last_scope or settings.scope
        basis_key = wm_state.last_basis or settings.basis

        scope_str = iface_(SCOPE_LABELS.get(scope_key, scope_key))
        if scope_key == counting.SCOPE_COLLECTION and settings.target_collection is not None:
            coll_label = getattr(
                settings.target_collection,
                "name_full",
                settings.target_collection.name,
            )
            scope_str = f"{scope_str}: {coll_label}"

        basis_default_str = (
            iface_("Original")
            if basis_key == counting.BASIS_ORIGINAL
            else iface_("Evaluated")
        )

        headers = [
            iface_("Name"),
            iface_("Type"),
            iface_("Collection"),
            iface_("Triangles"),
            iface_("Vertices"),
            iface_("Faces"),
            iface_("Edges"),
            iface_("Share (%)"),
            iface_("Individual Budget"),
            iface_("Status"),
            iface_("Basis"),
            iface_("Scope"),
        ]

        try:
            with open(self.filepath, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                for row in wm_state.rows:
                    status_raw = STATUS_LABELS.get(row.budget_status, "")
                    status_str = iface_(status_raw) if status_raw else ""
                    row_basis_str = (
                        iface_("Original (Unevaluated)")
                        if row.is_unevaluated
                        else basis_default_str
                    )
                    writer.writerow([
                        row.display_name,
                        row.object_type,
                        row.collections_label,
                        "" if row.has_error else str(row.tris),
                        "" if row.has_error else str(row.verts),
                        "" if row.has_error else str(row.faces),
                        "" if row.has_error else str(row.edges),
                        ""
                        if (row.has_error or row.is_unevaluated)
                        else f"{row.share_pct:.2f}",
                        str(row.budget_tris) if row.budget_tris > 0 else "",
                        status_str,
                        row_basis_str,
                        scope_str,
                    ])
        except OSError as exc:
            self.report(
                {"WARNING"},
                iface_("Failed to write CSV: {error}").format(error=str(exc)),
            )
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            iface_("Exported {count} rows to {filename}").format(
                count=len(wm_state.rows),
                filename=os.path.basename(self.filepath),
            ),
        )
        return {"FINISHED"}


CLASSES = (
    EPC_OT_refresh,
    EPC_OT_resume_auto,
    EPC_OT_select_object,
    EPC_OT_focus_object,
    EPC_OT_export_csv,
)


def register_ops() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister_ops() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
