# SPDX-License-Identifier: GPL-3.0-or-later
"""3D Viewport Sidebar UIList and Panels (tab: Polycount)."""

from __future__ import annotations

import bpy

from . import counting, ops, props
from .translations import TRANSLATION_CONTEXT, iface as iface_

_VALID_ICONS = frozenset(
    bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys()
)

TYPE_ICONS = {
    "MESH": "OUTLINER_OB_MESH",
    "CURVE": "OUTLINER_OB_CURVE",
    "SURFACE": "OUTLINER_OB_SURFACE",
    "FONT": "OUTLINER_OB_FONT",
    "META": "OUTLINER_OB_META",
}
if "OUTLINER_OB_EMPTY" in _VALID_ICONS:
    TYPE_ICONS["EMPTY"] = "OUTLINER_OB_EMPTY"

STATUS_ICONS = {
    counting.STATUS_NONE: "BLANK1",
    counting.STATUS_OK: "CHECKMARK",
    counting.STATUS_WARNING: "ERROR",
    counting.STATUS_OVER: "CANCEL",
    counting.STATUS_UNEVALUATED: "INFO",
    counting.STATUS_INCOMPLETE: "INFO",
    counting.STATUS_COUNT_ERROR: "CANCEL",
}


def safe_icon(name: str, fallback: str = "DOT") -> str:
    if name in _VALID_ICONS:
        return name
    return fallback if fallback in _VALID_ICONS else "NONE"


def _draw_progress_or_label(layout, *, ratio: float, text: str, is_over: bool) -> None:
    sub = layout.row(align=True)
    sub.alert = is_over
    clamped = min(1.0, max(0.0, ratio))
    if hasattr(sub, "progress"):
        sub.progress(factor=clamped, type="BAR", text=text)
    else:
        filled = round(clamped * 10)
        bar = "\u25a0" * filled + "\u25a1" * (10 - filled)
        sub.label(text=f"{text} {bar}", translate=False)


class EPC_UL_rows(bpy.types.UIList):
    # Read-only per-object polygon count table (no counting inside draw_item).

    def draw_item(
        self,
        context,
        layout,
        _data,
        item,
        _icon,
        _active_data,
        _active_propname,
        index,
    ):
        settings = context.scene.epc_settings
        show_edges = settings.show_edges

        row = layout.row(align=True)
        if item.is_hidden or props.is_state_stale(context, wm_state=_data):
            row.active = False

        split = row.split(factor=0.33, align=True)
        name_row = split.row(align=True)
        type_icon = safe_icon(TYPE_ICONS.get(item.object_type, "DOT"))
        name_label = (
            f"[{iface_('Base')}] {item.display_name}"
            if item.is_unevaluated
            else item.display_name
        )
        op = name_row.operator(
            "epc.select_object",
            text=name_label,
            icon=type_icon,
            emboss=False,
            translate=False,
        )
        op.index = index

        rest = split.row(align=True)
        if item.has_error:
            err_sub = rest.row(align=True)
            err_sub.alert = True
            err_sub.label(
                text="Cannot count",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon(STATUS_ICONS[counting.STATUS_COUNT_ERROR]),
            )
            return

        cols_split = rest.split(factor=0.70, align=True)
        nums = cols_split.row(align=True)
        nums.label(text=f"{item.tris:,}", translate=False)
        nums.label(text=f"{item.verts:,}", translate=False)
        nums.label(text=f"{item.faces:,}", translate=False)
        if show_edges:
            nums.label(text=f"{item.edges:,}", translate=False)
        share_str = "\u2014" if item.is_unevaluated else f"{item.share_pct:.0f}%"
        nums.label(text=share_str, translate=False)

        bcol = cols_split.row(align=True)
        if item.budget_tris > 0:
            if item.budget_status == counting.STATUS_OVER:
                bcol.alert = True
            b_icon = safe_icon(STATUS_ICONS.get(item.budget_status, "BLANK1"))
            bcol.label(
                text=f"{item.unit_tris:,}/{item.budget_tris:,}",
                icon=b_icon,
                translate=False,
            )
        elif item.is_unevaluated:
            bcol.label(
                text="Base",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon(STATUS_ICONS[counting.STATUS_UNEVALUATED]),
            )
        else:
            bcol.label(text="\u2014", translate=False)


class EPC_PT_main(bpy.types.Panel):
    bl_label = "Easy Polycount"
    bl_idname = "EPC_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Polycount"
    bl_translation_context = TRANSLATION_CONTEXT

    def draw(self, context):
        layout = self.layout
        settings = context.scene.epc_settings
        wm_state = context.window_manager.epc_state

        # Top control bar: Scope, Basis, Refresh, Auto
        top = layout.row(align=True)
        top.prop(settings, "scope", text="", text_ctxt=TRANSLATION_CONTEXT)
        top.prop(settings, "basis", text="", text_ctxt=TRANSLATION_CONTEXT)
        top.operator(
            "epc.refresh",
            text="",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("FILE_REFRESH"),
        )
        top.prop(settings, "auto_update", text_ctxt=TRANSLATION_CONTEXT, toggle=True)

        if settings.scope == counting.SCOPE_COLLECTION:
            layout.prop(settings, "target_collection", text_ctxt=TRANSLATION_CONTEXT)

        # Auto-pause notification banner (4.5)
        if wm_state.auto_paused:
            pbox = layout.box()
            prow = pbox.row(align=True)
            prow.label(
                text=iface_("Switched to manual refresh ({ms:.0f} ms)").format(
                    ms=wm_state.last_elapsed_ms
                ),
                icon=safe_icon("ERROR"),
                translate=False,
            )
            prow.operator(
                "epc.resume_auto",
                text="Resume Auto",
                text_ctxt=TRANSLATION_CONTEXT,
            )

        # Summary section (4.1, 4.2, 4.4)
        is_stale = props.is_state_stale(context, wm_state=wm_state)
        sbox = layout.box()
        if not wm_state.has_counted:
            sbox.label(
                text="Click Refresh to count",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon("INFO"),
            )
            sbox.operator(
                "epc.refresh",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon("FILE_REFRESH"),
            )
        elif is_stale:
            warn_row = sbox.row(align=True)
            warn_row.alert = True
            warn_row.label(
                text="Outdated",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon("ERROR"),
            )
            counted_target = (
                f"{wm_state.last_scene_name} / {wm_state.last_view_layer_name}"
                if wm_state.last_view_layer_name
                else wm_state.last_scene_name
            )
            if counted_target:
                sbox.label(
                    text=iface_("Counted for: {target}").format(target=counted_target),
                    icon=safe_icon("INFO"),
                    translate=False,
                )
            sbox.label(
                text="Click Refresh to count",
                text_ctxt=TRANSLATION_CONTEXT,
            )
            sbox.operator(
                "epc.refresh",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon("FILE_REFRESH"),
            )
        else:
            hrow = sbox.row(align=True)
            hrow.label(
                text=iface_("Total: {count} objects").format(
                    count=f"{wm_state.object_count:,}"
                ),
                translate=False,
            )
            status = wm_state.overall_status
            if status != counting.STATUS_NONE:
                st_sub = hrow.row(align=True)
                if status == counting.STATUS_OVER:
                    st_sub.alert = True
                st_label = ops.STATUS_LABELS.get(status, "")
                st_icon = safe_icon(STATUS_ICONS.get(status, "INFO"))
                st_sub.label(
                    text=st_label,
                    text_ctxt=TRANSLATION_CONTEXT,
                    icon=st_icon,
                )

            if settings.max_tris > 0:
                ratio = wm_state.total_tris / settings.max_tris
                bar_txt = (
                    f"{iface_('Triangles')}: {wm_state.total_tris:,} / "
                    f"{settings.max_tris:,} ({ratio * 100.0:.0f}%)"
                )
                _draw_progress_or_label(
                    sbox,
                    ratio=ratio,
                    text=bar_txt,
                    is_over=(wm_state.tris_budget_status == counting.STATUS_OVER),
                )
            else:
                sbox.label(
                    text=f"{iface_('Triangles')}: {wm_state.total_tris:,}",
                    translate=False,
                )

            if settings.max_verts > 0:
                vratio = wm_state.total_verts / settings.max_verts
                vbar_txt = (
                    f"{iface_('Vertices')}: {wm_state.total_verts:,} / "
                    f"{settings.max_verts:,} ({vratio * 100.0:.0f}%)"
                )
                _draw_progress_or_label(
                    sbox,
                    ratio=vratio,
                    text=vbar_txt,
                    is_over=(wm_state.verts_budget_status == counting.STATUS_OVER),
                )
            else:
                sbox.label(
                    text=f"{iface_('Vertices')}: {wm_state.total_verts:,}",
                    translate=False,
                )

            if settings.show_edges:
                sbox.label(
                    text=iface_("Faces: {faces}   Edges: {edges}").format(
                        faces=f"{wm_state.total_faces:,}",
                        edges=f"{wm_state.total_edges:,}",
                    ),
                    translate=False,
                )
            else:
                sbox.label(
                    text=iface_("Faces: {faces}").format(
                        faces=f"{wm_state.total_faces:,}"
                    ),
                    translate=False,
                )

            if wm_state.unevaluated_count > 0:
                sbox.label(
                    text=iface_(
                        "Unevaluated: {count} ({tris} tris from base mesh)"
                    ).format(
                        count=wm_state.unevaluated_count,
                        tris=f"{wm_state.unevaluated_tris:,}",
                    ),
                    icon=safe_icon("INFO"),
                    translate=False,
                )

            if wm_state.error_count > 0:
                erow = sbox.row(align=True)
                erow.alert = True
                erow.label(
                    text=iface_("Count errors: {count}").format(
                        count=wm_state.error_count
                    ),
                    icon=safe_icon("CANCEL"),
                    translate=False,
                )

        # Filter & Sort bar
        frow = layout.row(align=True)
        frow.prop(
            settings,
            "filter_name",
            text="",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("VIEWZOOM"),
        )
        frow.prop(
            settings,
            "filter_budget_only",
            text_ctxt=TRANSLATION_CONTEXT,
            toggle=True,
        )

        srow = layout.row(align=True)
        srow.prop(settings, "sort_by", text="", text_ctxt=TRANSLATION_CONTEXT)
        srow.prop(settings, "show_edges", text_ctxt=TRANSLATION_CONTEXT, toggle=True)

        # Column headers matching EPC_UL_rows
        hdr = layout.row(align=True)
        hsplit = hdr.split(factor=0.33, align=True)
        hsplit.label(text="Name", text_ctxt=TRANSLATION_CONTEXT)
        hrest = hsplit.split(factor=0.70, align=True)
        hnums = hrest.row(align=True)
        hnums.label(text="Tris", text_ctxt=TRANSLATION_CONTEXT)
        hnums.label(text="Verts", text_ctxt=TRANSLATION_CONTEXT)
        hnums.label(text="Faces", text_ctxt=TRANSLATION_CONTEXT)
        if settings.show_edges:
            hnums.label(text="Edges", text_ctxt=TRANSLATION_CONTEXT)
        hnums.label(text="Share", text_ctxt=TRANSLATION_CONTEXT)
        hrest.label(text="Budget", text_ctxt=TRANSLATION_CONTEXT)

        list_col = layout.column()
        list_col.enabled = not is_stale
        list_col.template_list(
            "EPC_UL_rows",
            "",
            wm_state,
            "rows",
            wm_state,
            "active_index",
            rows=8,
        )

        # Selection & Focus action buttons (4.1 & 4.6)
        act_row = list_col.row(align=True)
        act_row.operator(
            "epc.select_object",
            text="Select",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("RESTRICT_SELECT_OFF"),
        )
        act_row.operator(
            "epc.focus_object",
            text="Focus",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("ZOOM_SELECTED"),
        )

        # Selected object individual budget (4.6 & 5)
        active_obj = context.view_layer.objects.active if context.view_layer else None
        obox = layout.box()
        if active_obj is not None and active_obj.type in counting.COUNTABLE_EVAL_TYPES:
            obox.label(
                text=iface_("Selected Object: {name}").format(
                    name=getattr(active_obj, "name_full", active_obj.name)
                ),
                icon=safe_icon(TYPE_ICONS.get(active_obj.type, "DOT")),
                translate=False,
            )
            editable = counting.is_budget_editable(active_obj)
            brow = obox.row(align=True)
            brow.enabled = editable
            if hasattr(active_obj, "epc_props"):
                brow.prop(
                    active_obj.epc_props,
                    "max_tris",
                    text="Object Budget",
                    text_ctxt=TRANSLATION_CONTEXT,
                )
            if not editable:
                obox.label(
                    text="Read-only (linked or library override)",
                    text_ctxt=TRANSLATION_CONTEXT,
                    icon=safe_icon("INFO"),
                )
        else:
            obox.label(
                text="No countable object active",
                text_ctxt=TRANSLATION_CONTEXT,
                icon=safe_icon("INFO"),
            )

        layout.operator(
            "epc.export_csv",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("EXPORT"),
        )


class EPC_PT_budget(bpy.types.Panel):
    bl_label = "Scene Budget"
    bl_idname = "EPC_PT_budget"
    bl_parent_id = "EPC_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Polycount"
    bl_translation_context = TRANSLATION_CONTEXT
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.epc_settings
        col = layout.column(align=True)
        col.prop(settings, "max_tris", text_ctxt=TRANSLATION_CONTEXT)
        col.prop(settings, "max_verts", text_ctxt=TRANSLATION_CONTEXT)
        col.prop(settings, "warning_threshold", text_ctxt=TRANSLATION_CONTEXT)
        col.separator()
        col.prop(settings, "update_interval", text_ctxt=TRANSLATION_CONTEXT)
        layout.label(
            text="Default values are examples, not official platform limits",
            text_ctxt=TRANSLATION_CONTEXT,
            icon=safe_icon("INFO"),
        )


CLASSES = (
    EPC_UL_rows,
    EPC_PT_main,
    EPC_PT_budget,
)


def register_ui() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister_ui() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
