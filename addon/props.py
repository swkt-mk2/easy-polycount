# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender PropertyGroups for Scene settings, Object budgets, and WindowManager table rows."""

import time

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from . import counting
from .translations import TRANSLATION_CONTEXT

AUTO_PAUSE_MS = 100.0
_FLOAT32_MAX = 3.4e38
_is_syncing = False


def is_syncing() -> bool:
    return _is_syncing


def _parse_int_str(raw: str, default: int = 0) -> int:
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _format_int_str(value: int) -> str:
    return str(int(value))


def _to_int32(value: int) -> int:
    v = int(value)
    if counting._INT32_MIN <= v <= counting._INT32_MAX:
        return v
    wrapped = ((v - counting._INT32_MIN) % counting._UINT32_MOD) + counting._INT32_MIN
    return wrapped if wrapped != 0 else 1


def _clamp_float32(value: float) -> float:
    f = float(value)
    if f != f:
        return 0.0
    if f > _FLOAT32_MAX:
        return _FLOAT32_MAX
    if f < -_FLOAT32_MAX:
        return -_FLOAT32_MAX
    return f


def _int_str_property(backing_attr: str, default: int = 0):
    def _getter(self) -> int:
        return _parse_int_str(getattr(self, backing_attr, ""), default)

    def _setter(self, value: int) -> None:
        setattr(self, backing_attr, _format_int_str(value))

    return property(_getter, _setter)


def _resolve_scene_and_view_layer(context=None, scene=None, view_layer=None):
    ctx = context if context is not None else bpy.context
    wm = getattr(ctx, "window_manager", None)
    if wm is None and bpy.data.window_managers:
        wm = bpy.data.window_managers[0]

    win = getattr(ctx, "window", None)
    if win is None and wm is not None and len(wm.windows) > 0:
        win = wm.windows[0]

    if scene is None:
        scene = getattr(ctx, "scene", None)
    if view_layer is None:
        view_layer = getattr(ctx, "view_layer", None)

    if (scene is None or view_layer is None) and win is not None:
        if scene is None:
            scene = win.scene
        if view_layer is None and win.scene == scene:
            view_layer = win.view_layer

    if (
        scene is not None
        and view_layer is not None
        and scene.view_layers.get(view_layer.name) != view_layer
    ):
        if win is not None and win.scene == scene and win.view_layer is not None:
            view_layer = win.view_layer
        elif len(scene.view_layers) > 0:
            view_layer = scene.view_layers[0]

    if view_layer is None and scene is not None and len(scene.view_layers) > 0:
        view_layer = scene.view_layers[0]

    return wm, scene, view_layer


def is_state_stale(
    context=None,
    *,
    wm_state=None,
    scene=None,
    view_layer=None,
) -> bool:
    """Return True when counted rows belong to a different scene or view layer."""
    wm, cur_scene, cur_vl = _resolve_scene_and_view_layer(
        context=context,
        scene=scene,
        view_layer=view_layer,
    )
    if wm_state is None and wm is not None:
        wm_state = getattr(wm, "epc_state", None)
    if wm_state is None or not wm_state.has_counted:
        return False
    if cur_scene is None or cur_vl is None:
        return True
    cur_scene_uid = counting.get_id_session_uid(cur_scene)
    if wm_state.last_scene_uid != 0 and cur_scene_uid != 0:
        if wm_state.last_scene_uid != cur_scene_uid:
            return True
    elif wm_state.last_scene_name != cur_scene.name:
        return True
    if wm_state.last_view_layer_name != cur_vl.name:
        return True
    last_vl_ptr = wm_state.last_view_layer_ptr
    if last_vl_ptr != 0 and last_vl_ptr != cur_vl.as_pointer():
        return True
    return False


def invalidate_deleted_view_layer(wm=None) -> None:
    """Tombstone last_view_layer_ptr if the counted view layer was deleted from its scene."""
    if _is_syncing:
        return
    if wm is None:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is None and bpy.data.window_managers:
            wm = bpy.data.window_managers[0]
    if wm is None:
        return
    wm_state = getattr(wm, "epc_state", None)
    if wm_state is None or not wm_state.has_counted:
        return
    last_ptr = wm_state.last_view_layer_ptr
    if last_ptr <= 0:
        return
    target_scene = None
    if wm_state.last_scene_uid != 0:
        for sc in bpy.data.scenes:
            if counting.get_id_session_uid(sc) == wm_state.last_scene_uid:
                target_scene = sc
                break
    elif wm_state.last_scene_name:
        target_scene = bpy.data.scenes.get(wm_state.last_scene_name)
    if target_scene is None:
        return
    if not any(vl.as_pointer() == last_ptr for vl in target_scene.view_layers):
        wm_state.last_view_layer_ptr_str = "-1"


def _resolve_context_targets(context=None, scene=None, view_layer=None, depsgraph=None):
    ctx = context if context is not None else bpy.context
    if depsgraph is not None:
        if scene is None:
            scene = getattr(depsgraph, "scene", None)
        if view_layer is None:
            view_layer = getattr(depsgraph, "view_layer", None)

    wm, scene, view_layer = _resolve_scene_and_view_layer(
        context=ctx,
        scene=scene,
        view_layer=view_layer,
    )

    if depsgraph is None and scene is not None and view_layer is None and len(scene.view_layers) > 0:
        view_layer = scene.view_layers[0]

    if depsgraph is None and scene is not None and view_layer is not None:
        if getattr(ctx, "scene", None) == scene and getattr(ctx, "view_layer", None) == view_layer:
            depsgraph = ctx.evaluated_depsgraph_get()
        else:
            win = getattr(ctx, "window", None)
            if win is not None and (win.scene != scene or win.view_layer != view_layer):
                win = None
            if win is None and wm is not None:
                for candidate in wm.windows:
                    if candidate.scene == scene and candidate.view_layer == view_layer:
                        win = candidate
                        break
                if win is None:
                    for candidate in wm.windows:
                        if candidate.scene == scene:
                            win = candidate
                            break
            override_kw = {"scene": scene, "view_layer": view_layer}
            if win is not None:
                override_kw["window"] = win
            with ctx.temp_override(**override_kw):
                depsgraph = bpy.context.evaluated_depsgraph_get()

    return wm, scene, view_layer, depsgraph


def _snapshot_wm_state(wm_state) -> dict:
    row_snaps = [
        (
            r.object_name,
            r.object_name_full,
            r.library_path,
            r.is_linked,
            r.object_session_uid,
            r.display_name,
            r.fallback_object_name,
            r.fallback_object_name_full,
            r.fallback_library_path,
            r.fallback_is_linked,
            r.fallback_session_uid,
            r.object_type,
            r.collections_label,
            r.instance_count_str,
            r.has_instances,
            r.tris_str,
            r.unit_tris_str,
            r.verts_str,
            r.faces_str,
            r.edges_str,
            r.share_pct,
            r.budget_tris_str,
            r.budget_pct,
            r.budget_status,
            r.is_hidden,
            r.is_unevaluated,
            r.has_error,
            r.error_message,
        )
        for r in wm_state.rows
    ]
    return {
        "rows": row_snaps,
        "active_index": wm_state.active_index,
        "has_counted": wm_state.has_counted,
        "object_count_str": wm_state.object_count_str,
        "total_tris_str": wm_state.total_tris_str,
        "total_verts_str": wm_state.total_verts_str,
        "total_faces_str": wm_state.total_faces_str,
        "total_edges_str": wm_state.total_edges_str,
        "unevaluated_count_str": wm_state.unevaluated_count_str,
        "unevaluated_tris_str": wm_state.unevaluated_tris_str,
        "error_count_str": wm_state.error_count_str,
        "tris_budget_status": wm_state.tris_budget_status,
        "verts_budget_status": wm_state.verts_budget_status,
        "overall_status": wm_state.overall_status,
        "last_elapsed_ms": wm_state.last_elapsed_ms,
        "last_scope": wm_state.last_scope,
        "last_basis": wm_state.last_basis,
        "last_scene_name": wm_state.last_scene_name,
        "last_scene_uid": wm_state.last_scene_uid,
        "last_view_layer_name": wm_state.last_view_layer_name,
        "last_view_layer_ptr_str": wm_state.last_view_layer_ptr_str,
    }


def _restore_wm_state(wm_state, snap: dict) -> None:
    wm_state.rows.clear()
    for row_data in snap["rows"]:
        item = wm_state.rows.add()
        (
            item.object_name,
            item.object_name_full,
            item.library_path,
            item.is_linked,
            item.object_session_uid,
            item.display_name,
            item.fallback_object_name,
            item.fallback_object_name_full,
            item.fallback_library_path,
            item.fallback_is_linked,
            item.fallback_session_uid,
            item.object_type,
            item.collections_label,
            item.instance_count_str,
            item.has_instances,
            item.tris_str,
            item.unit_tris_str,
            item.verts_str,
            item.faces_str,
            item.edges_str,
            item.share_pct,
            item.budget_tris_str,
            item.budget_pct,
            item.budget_status,
            item.is_hidden,
            item.is_unevaluated,
            item.has_error,
            item.error_message,
        ) = row_data
    wm_state.active_index = snap["active_index"]
    wm_state.has_counted = snap["has_counted"]
    wm_state.object_count_str = snap["object_count_str"]
    wm_state.total_tris_str = snap["total_tris_str"]
    wm_state.total_verts_str = snap["total_verts_str"]
    wm_state.total_faces_str = snap["total_faces_str"]
    wm_state.total_edges_str = snap["total_edges_str"]
    wm_state.unevaluated_count_str = snap["unevaluated_count_str"]
    wm_state.unevaluated_tris_str = snap["unevaluated_tris_str"]
    wm_state.error_count_str = snap["error_count_str"]
    wm_state.tris_budget_status = snap["tris_budget_status"]
    wm_state.verts_budget_status = snap["verts_budget_status"]
    wm_state.overall_status = snap["overall_status"]
    wm_state.last_elapsed_ms = snap["last_elapsed_ms"]
    wm_state.last_scope = snap["last_scope"]
    wm_state.last_basis = snap["last_basis"]
    wm_state.last_scene_name = snap["last_scene_name"]
    wm_state.last_scene_uid = snap["last_scene_uid"]
    wm_state.last_view_layer_name = snap["last_view_layer_name"]
    wm_state.last_view_layer_ptr_str = snap["last_view_layer_ptr_str"]


def apply_count_result(
    wm_state,
    result: counting.SceneCountResult,
    *,
    scope: str = "",
    basis: str = "",
    scene_name: str = "",
    scene_uid: int = 0,
    view_layer_name: str = "",
    view_layer_ptr: int = 0,
) -> None:
    """Validate and atomically write SceneCountResult into WindowManager.epc_state."""
    prev_uid_key = None
    prev_ident = None
    if 0 <= wm_state.active_index < len(wm_state.rows):
        prev_row = wm_state.rows[wm_state.active_index]
        if prev_row.object_session_uid != 0:
            prev_uid_key = (
                prev_row.object_session_uid,
                prev_row.is_unevaluated,
                prev_row.has_error,
            )
        prev_ident = (
            prev_row.object_name,
            prev_row.is_linked,
            prev_row.library_path,
            prev_row.object_name_full,
            prev_row.is_unevaluated,
            prev_row.has_error,
        )

    prepared_rows = []
    new_active = 0
    found_prev = False
    for idx, rec in enumerate(result.rows):
        obj_uid = _to_int32(rec.object_session_uid)
        fb_uid = _to_int32(rec.fallback_session_uid)
        prepared_rows.append((
            str(rec.object_name),
            str(rec.object_name_full),
            str(rec.library_path),
            bool(rec.is_linked),
            obj_uid,
            str(rec.display_name),
            str(rec.fallback_object_name),
            str(rec.fallback_object_name_full),
            str(rec.fallback_library_path),
            bool(rec.fallback_is_linked),
            fb_uid,
            str(rec.object_type),
            str(rec.collections_label),
            _format_int_str(rec.instance_count),
            bool(rec.has_instances),
            _format_int_str(rec.tris),
            _format_int_str(rec.unit_tris),
            _format_int_str(rec.verts),
            _format_int_str(rec.faces),
            _format_int_str(rec.edges),
            _clamp_float32(rec.share_pct),
            _format_int_str(rec.budget_tris),
            _clamp_float32(rec.budget_pct),
            str(rec.budget_status),
            bool(rec.is_hidden),
            bool(rec.is_unevaluated),
            bool(rec.has_error),
            str(rec.error_message),
        ))
        if not found_prev:
            if prev_uid_key is not None and obj_uid != 0:
                if (obj_uid, bool(rec.is_unevaluated), bool(rec.has_error)) == prev_uid_key:
                    new_active = idx
                    found_prev = True
            elif prev_ident is not None:
                rec_ident = (
                    str(rec.object_name),
                    bool(rec.is_linked),
                    str(rec.library_path),
                    str(rec.object_name_full),
                    bool(rec.is_unevaluated),
                    bool(rec.has_error),
                )
                if rec_ident == prev_ident:
                    new_active = idx
                    found_prev = True

    if len(prepared_rows) == 0:
        resolved_active = 0
    elif found_prev:
        resolved_active = min(max(0, new_active), counting._INT32_MAX)
    else:
        max_idx = min(len(prepared_rows) - 1, counting._INT32_MAX)
        resolved_active = min(max(0, wm_state.active_index), max_idx)

    summary_object_count = _format_int_str(result.object_count)
    summary_total_tris = _format_int_str(result.total_tris)
    summary_total_verts = _format_int_str(result.total_verts)
    summary_total_faces = _format_int_str(result.total_faces)
    summary_total_edges = _format_int_str(result.total_edges)
    summary_uneval_count = _format_int_str(result.unevaluated_count)
    summary_uneval_tris = _format_int_str(result.unevaluated_tris)
    summary_error_count = _format_int_str(result.error_count)
    summary_tris_status = str(result.tris_budget_status)
    summary_verts_status = str(result.verts_budget_status)
    summary_overall_status = str(result.overall_status)
    summary_scene_uid = _to_int32(scene_uid)
    summary_vl_ptr = _format_int_str(view_layer_ptr)
    summary_scope = str(scope)
    summary_basis = str(basis)
    summary_scene_name = str(scene_name)
    summary_vl_name = str(view_layer_name)

    backup = _snapshot_wm_state(wm_state)
    try:
        wm_state.rows.clear()
        for row_data in prepared_rows:
            item = wm_state.rows.add()
            (
                item.object_name,
                item.object_name_full,
                item.library_path,
                item.is_linked,
                item.object_session_uid,
                item.display_name,
                item.fallback_object_name,
                item.fallback_object_name_full,
                item.fallback_library_path,
                item.fallback_is_linked,
                item.fallback_session_uid,
                item.object_type,
                item.collections_label,
                item.instance_count_str,
                item.has_instances,
                item.tris_str,
                item.unit_tris_str,
                item.verts_str,
                item.faces_str,
                item.edges_str,
                item.share_pct,
                item.budget_tris_str,
                item.budget_pct,
                item.budget_status,
                item.is_hidden,
                item.is_unevaluated,
                item.has_error,
                item.error_message,
            ) = row_data

        wm_state.active_index = resolved_active
        wm_state.has_counted = True
        wm_state.object_count_str = summary_object_count
        wm_state.total_tris_str = summary_total_tris
        wm_state.total_verts_str = summary_total_verts
        wm_state.total_faces_str = summary_total_faces
        wm_state.total_edges_str = summary_total_edges
        wm_state.unevaluated_count_str = summary_uneval_count
        wm_state.unevaluated_tris_str = summary_uneval_tris
        wm_state.error_count_str = summary_error_count
        wm_state.tris_budget_status = summary_tris_status
        wm_state.verts_budget_status = summary_verts_status
        wm_state.overall_status = summary_overall_status
        wm_state.last_scope = summary_scope
        wm_state.last_basis = summary_basis
        wm_state.last_scene_name = summary_scene_name
        wm_state.last_scene_uid = summary_scene_uid
        wm_state.last_view_layer_name = summary_vl_name
        wm_state.last_view_layer_ptr_str = summary_vl_ptr
    except Exception:
        _restore_wm_state(wm_state, backup)
        raise


def sync_wm_state(
    context=None,
    *,
    scene=None,
    view_layer=None,
    depsgraph=None,
    is_auto: bool = False,
    mesh_counter=None,
) -> counting.SceneCountResult | None:
    """Count the scene and populate WindowManager.epc_state (all SKIP_SAVE)."""
    global _is_syncing
    if _is_syncing:
        return None

    _is_syncing = True
    try:
        t_sync_0 = time.perf_counter()
        wm, scene, view_layer, depsgraph = _resolve_context_targets(
            context=context,
            scene=scene,
            view_layer=view_layer,
            depsgraph=depsgraph,
        )
        if wm is None or scene is None or view_layer is None:
            return None
        if not is_auto:
            from . import handlers

            # Drop only a reservation this manual count supersedes (same target) or one
            # that no window shows; another window's pending refresh is kept.
            handlers.cancel_pending_for_manual_count(scene, view_layer, wm=wm)
        settings = getattr(scene, "epc_settings", None)
        wm_state = getattr(wm, "epc_state", None)
        if settings is None or wm_state is None:
            return None
        if settings.basis == counting.BASIS_EVALUATED and depsgraph is None:
            return None

        result = counting.count_scene(
            scene,
            view_layer,
            depsgraph,
            scope=settings.scope,
            target_collection=settings.target_collection,
            basis=settings.basis,
            sort_by=settings.sort_by,
            filter_name=settings.filter_name,
            filter_budget_only=settings.filter_budget_only,
            max_tris=settings.max_tris,
            max_verts=settings.max_verts,
            warning_threshold=settings.warning_threshold,
            mesh_counter=mesh_counter,
        )

        apply_count_result(
            wm_state,
            result,
            scope=settings.scope,
            basis=settings.basis,
            scene_name=scene.name,
            scene_uid=counting.get_id_session_uid(scene),
            view_layer_name=view_layer.name,
            view_layer_ptr=view_layer.as_pointer(),
        )

        total_elapsed_ms = (time.perf_counter() - t_sync_0) * 1000.0
        result.elapsed_ms = total_elapsed_ms
        wm_state.last_elapsed_ms = _clamp_float32(total_elapsed_ms)

        if is_auto and total_elapsed_ms > AUTO_PAUSE_MS:
            wm_state.auto_paused = True

        return result
    finally:
        _is_syncing = False


def reset_wm_state(wm=None) -> None:
    """Clear transient WindowManager state (used on load_post)."""
    global _is_syncing
    if wm is None:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is None and bpy.data.window_managers:
            wm = bpy.data.window_managers[0]
    if wm is None:
        return
    wm_state = getattr(wm, "epc_state", None)
    if wm_state is None:
        return
    prev = _is_syncing
    _is_syncing = True
    try:
        wm_state.rows.clear()
        wm_state.active_index = 0
        wm_state.has_counted = False
        wm_state.object_count_str = "0"
        wm_state.total_tris_str = "0"
        wm_state.total_verts_str = "0"
        wm_state.total_faces_str = "0"
        wm_state.total_edges_str = "0"
        wm_state.unevaluated_count_str = "0"
        wm_state.unevaluated_tris_str = "0"
        wm_state.error_count_str = "0"
        wm_state.tris_budget_status = counting.STATUS_NONE
        wm_state.verts_budget_status = counting.STATUS_NONE
        wm_state.overall_status = counting.STATUS_NONE
        wm_state.auto_paused = False
        wm_state.last_elapsed_ms = 0.0
        wm_state.last_scope = ""
        wm_state.last_basis = ""
        wm_state.last_scene_name = ""
        wm_state.last_scene_uid = 0
        wm_state.last_view_layer_name = ""
        wm_state.last_view_layer_ptr_str = "0"
    finally:
        _is_syncing = prev


def _on_setting_changed(self, context) -> None:
    if _is_syncing:
        return
    sync_wm_state(context=context, is_auto=False)


def _on_auto_update_changed(self, context) -> None:
    if _is_syncing:
        return
    wm = getattr(context, "window_manager", None)
    if wm is not None and hasattr(wm, "epc_state"):
        wm.epc_state.auto_paused = False
    if self.auto_update:
        sync_wm_state(context=context, is_auto=False)
    else:
        from . import handlers

        pending = handlers.get_pending_target()
        owner_scene = getattr(self, "id_data", None)
        if pending is not None and owner_scene is not None:
            owner_uid = counting.get_id_session_uid(owner_scene)
            if (
                (pending.scene_uid != 0 and pending.scene_uid == owner_uid)
                or (pending.scene_uid == 0 and pending.scene_name == owner_scene.name)
            ):
                handlers.cancel_pending_refresh()


def _on_object_budget_changed(self, context) -> None:
    if _is_syncing:
        return
    sync_wm_state(context=context, is_auto=False)


class EPC_ObjectProps(bpy.types.PropertyGroup):
    max_tris: IntProperty(
        name="Object Budget",
        description="Per-object triangle limit (0 = disabled; compared against 1 copy)",
        translation_context=TRANSLATION_CONTEXT,
        default=0,
        min=0,
        soft_max=10_000_000,
        update=_on_object_budget_changed,
    )


class EPC_SceneSettings(bpy.types.PropertyGroup):
    scope: EnumProperty(
        name="Scope",
        description="Which objects to include in the polygon count",
        translation_context=TRANSLATION_CONTEXT,
        default=counting.SCOPE_VISIBLE,
        items=[
            (
                counting.SCOPE_VISIBLE,
                "Visible",
                "Objects visible in the current view layer",
            ),
            (
                counting.SCOPE_SELECTED,
                "Selected",
                "Selected objects in the current view layer",
            ),
            (
                counting.SCOPE_SCENE,
                "Entire Scene",
                "All objects in the scene, including hidden ones",
            ),
            (
                counting.SCOPE_COLLECTION,
                "Collection",
                "Objects in the specified collection and its children",
            ),
        ],
        update=_on_setting_changed,
    )
    target_collection: PointerProperty(
        name="Collection",
        description="Target collection to count (includes child collections)",
        translation_context=TRANSLATION_CONTEXT,
        type=bpy.types.Collection,
        update=_on_setting_changed,
    )
    basis: EnumProperty(
        name="Basis",
        description="How meshes are evaluated before counting",
        translation_context=TRANSLATION_CONTEXT,
        default=counting.BASIS_EVALUATED,
        items=[
            (
                counting.BASIS_EVALUATED,
                "Evaluated",
                "Count evaluated mesh after modifiers and instances",
            ),
            (
                counting.BASIS_ORIGINAL,
                "Original",
                "Count base mesh before modifiers without expanding instances",
            ),
        ],
        update=_on_setting_changed,
    )
    sort_by: EnumProperty(
        name="Sort By",
        description="Sort order for the object list",
        translation_context=TRANSLATION_CONTEXT,
        default=counting.SORT_TRIS,
        items=[
            (
                counting.SORT_TRIS,
                "Triangles",
                "Sort by triangle count (descending)",
            ),
            (
                counting.SORT_VERTS,
                "Vertices",
                "Sort by vertex count (descending)",
            ),
            (
                counting.SORT_FACES,
                "Faces",
                "Sort by face count (descending)",
            ),
            (
                counting.SORT_NAME,
                "Name",
                "Sort by object name (ascending)",
            ),
        ],
        update=_on_setting_changed,
    )
    filter_name: StringProperty(
        name="Filter by Name",
        description="Show only objects whose name contains this text",
        translation_context=TRANSLATION_CONTEXT,
        default="",
        options={"TEXTEDIT_UPDATE"},
        update=_on_setting_changed,
    )
    filter_budget_only: BoolProperty(
        name="Over / Warning Only",
        description="Show only objects that reached warning or over-budget status",
        translation_context=TRANSLATION_CONTEXT,
        default=False,
        update=_on_setting_changed,
    )
    show_edges: BoolProperty(
        name="Show Edges",
        description="Display edge counts in the table and summary",
        translation_context=TRANSLATION_CONTEXT,
        default=False,
    )
    max_tris: IntProperty(
        name="Triangle Budget",
        description="Scene triangle limit (0 = disabled)",
        translation_context=TRANSLATION_CONTEXT,
        default=10_000,
        min=0,
        soft_max=10_000_000,
        update=_on_setting_changed,
    )
    max_verts: IntProperty(
        name="Vertex Budget",
        description="Scene vertex limit (0 = disabled)",
        translation_context=TRANSLATION_CONTEXT,
        default=0,
        min=0,
        soft_max=10_000_000,
        update=_on_setting_changed,
    )
    warning_threshold: IntProperty(
        name="Warning Threshold",
        description="Usage percentage at which budget warning starts",
        translation_context=TRANSLATION_CONTEXT,
        default=80,
        min=1,
        max=100,
        subtype="PERCENTAGE",
        update=_on_setting_changed,
    )
    auto_update: BoolProperty(
        name="Auto",
        description="Automatically recount after scene or mesh changes",
        translation_context=TRANSLATION_CONTEXT,
        default=True,
        update=_on_auto_update_changed,
    )
    update_interval: FloatProperty(
        name="Update Interval",
        description="Debounce delay in seconds before automatic recount",
        translation_context=TRANSLATION_CONTEXT,
        default=0.5,
        min=0.05,
        max=10.0,
        subtype="TIME_ABSOLUTE",
    )


class EPC_RowItem(bpy.types.PropertyGroup):
    object_name: StringProperty(default="", options={"SKIP_SAVE"})
    object_name_full: StringProperty(default="", options={"SKIP_SAVE"})
    library_path: StringProperty(default="", options={"SKIP_SAVE"})
    is_linked: BoolProperty(default=False, options={"SKIP_SAVE"})
    object_session_uid: IntProperty(default=0, options={"SKIP_SAVE"})
    display_name: StringProperty(default="", options={"SKIP_SAVE"})
    fallback_object_name: StringProperty(default="", options={"SKIP_SAVE"})
    fallback_object_name_full: StringProperty(default="", options={"SKIP_SAVE"})
    fallback_library_path: StringProperty(default="", options={"SKIP_SAVE"})
    fallback_is_linked: BoolProperty(default=False, options={"SKIP_SAVE"})
    fallback_session_uid: IntProperty(default=0, options={"SKIP_SAVE"})
    object_type: StringProperty(default="MESH", options={"SKIP_SAVE"})
    collections_label: StringProperty(default="", options={"SKIP_SAVE"})
    instance_count_str: StringProperty(default="1", options={"SKIP_SAVE"})
    has_instances: BoolProperty(default=False, options={"SKIP_SAVE"})
    tris_str: StringProperty(default="0", options={"SKIP_SAVE"})
    unit_tris_str: StringProperty(default="0", options={"SKIP_SAVE"})
    verts_str: StringProperty(default="0", options={"SKIP_SAVE"})
    faces_str: StringProperty(default="0", options={"SKIP_SAVE"})
    edges_str: StringProperty(default="0", options={"SKIP_SAVE"})
    share_pct: FloatProperty(default=0.0, options={"SKIP_SAVE"})
    budget_tris_str: StringProperty(default="0", options={"SKIP_SAVE"})
    budget_pct: FloatProperty(default=0.0, options={"SKIP_SAVE"})
    budget_status: StringProperty(default=counting.STATUS_NONE, options={"SKIP_SAVE"})
    is_hidden: BoolProperty(default=False, options={"SKIP_SAVE"})
    is_unevaluated: BoolProperty(default=False, options={"SKIP_SAVE"})
    has_error: BoolProperty(default=False, options={"SKIP_SAVE"})
    error_message: StringProperty(default="", options={"SKIP_SAVE"})

    instance_count = _int_str_property("instance_count_str", 1)
    tris = _int_str_property("tris_str", 0)
    unit_tris = _int_str_property("unit_tris_str", 0)
    verts = _int_str_property("verts_str", 0)
    faces = _int_str_property("faces_str", 0)
    edges = _int_str_property("edges_str", 0)
    budget_tris = _int_str_property("budget_tris_str", 0)


class EPC_WMState(bpy.types.PropertyGroup):
    rows: CollectionProperty(type=EPC_RowItem, options={"SKIP_SAVE"})
    active_index: IntProperty(default=0, options={"SKIP_SAVE"})
    has_counted: BoolProperty(default=False, options={"SKIP_SAVE"})
    object_count_str: StringProperty(default="0", options={"SKIP_SAVE"})
    total_tris_str: StringProperty(default="0", options={"SKIP_SAVE"})
    total_verts_str: StringProperty(default="0", options={"SKIP_SAVE"})
    total_faces_str: StringProperty(default="0", options={"SKIP_SAVE"})
    total_edges_str: StringProperty(default="0", options={"SKIP_SAVE"})
    unevaluated_count_str: StringProperty(default="0", options={"SKIP_SAVE"})
    unevaluated_tris_str: StringProperty(default="0", options={"SKIP_SAVE"})
    error_count_str: StringProperty(default="0", options={"SKIP_SAVE"})
    tris_budget_status: StringProperty(default=counting.STATUS_NONE, options={"SKIP_SAVE"})
    verts_budget_status: StringProperty(default=counting.STATUS_NONE, options={"SKIP_SAVE"})
    overall_status: StringProperty(default=counting.STATUS_NONE, options={"SKIP_SAVE"})
    auto_paused: BoolProperty(default=False, options={"SKIP_SAVE"})
    last_elapsed_ms: FloatProperty(default=0.0, options={"SKIP_SAVE"})
    last_scope: StringProperty(default="", options={"SKIP_SAVE"})
    last_basis: StringProperty(default="", options={"SKIP_SAVE"})
    last_scene_name: StringProperty(default="", options={"SKIP_SAVE"})
    last_scene_uid: IntProperty(default=0, options={"SKIP_SAVE"})
    last_view_layer_name: StringProperty(default="", options={"SKIP_SAVE"})
    last_view_layer_ptr_str: StringProperty(default="0", options={"SKIP_SAVE"})

    object_count = _int_str_property("object_count_str", 0)
    total_tris = _int_str_property("total_tris_str", 0)
    total_verts = _int_str_property("total_verts_str", 0)
    total_faces = _int_str_property("total_faces_str", 0)
    total_edges = _int_str_property("total_edges_str", 0)
    unevaluated_count = _int_str_property("unevaluated_count_str", 0)
    unevaluated_tris = _int_str_property("unevaluated_tris_str", 0)
    error_count = _int_str_property("error_count_str", 0)
    last_view_layer_ptr = _int_str_property("last_view_layer_ptr_str", 0)


CLASSES = (
    EPC_ObjectProps,
    EPC_SceneSettings,
    EPC_RowItem,
    EPC_WMState,
)


def register_props() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.epc_props = PointerProperty(type=EPC_ObjectProps)
    bpy.types.Scene.epc_settings = PointerProperty(type=EPC_SceneSettings)
    bpy.types.WindowManager.epc_state = PointerProperty(
        type=EPC_WMState,
        options={"SKIP_SAVE"},
    )


def unregister_props() -> None:
    if hasattr(bpy.types.WindowManager, "epc_state"):
        del bpy.types.WindowManager.epc_state
    if hasattr(bpy.types.Scene, "epc_settings"):
        del bpy.types.Scene.epc_settings
    if hasattr(bpy.types.Object, "epc_props"):
        del bpy.types.Object.epc_props
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
