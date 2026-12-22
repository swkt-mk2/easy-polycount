# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent app handlers and debounced timer for automatic recounting."""

from __future__ import annotations

import time
from dataclasses import dataclass

import bpy
from bpy.app.handlers import persistent

from . import counting, props


@dataclass(frozen=True)
class _PendingTarget:
    scene_uid: int
    scene_name: str
    view_layer_name: str
    view_layer_ptr: int


_MSGBUS_OWNER = object()
_pending_deadline = 0.0
_pending_dirty = False
_pending_target: _PendingTarget | None = None


def get_pending_target() -> _PendingTarget | None:
    return _pending_target


def _resolve_schedule_target(scene=None, view_layer=None, depsgraph=None):
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None and bpy.data.window_managers:
        wm = bpy.data.window_managers[0]

    if depsgraph is not None:
        if scene is None:
            scene = getattr(depsgraph, "scene", None)
        if view_layer is None:
            view_layer = getattr(depsgraph, "view_layer", None)

    ctx_win = getattr(bpy.context, "window", None)
    ctx_scene = getattr(bpy.context, "scene", None)
    ctx_vl = getattr(bpy.context, "view_layer", None)

    if scene is None:
        if ctx_scene is not None:
            scene = ctx_scene
        elif ctx_win is not None:
            scene = ctx_win.scene
        elif wm is not None and len(wm.windows) > 0:
            scene = wm.windows[0].scene

    if scene is None:
        return wm, None, None

    if view_layer is not None:
        vl_in_sc = scene.view_layers.get(view_layer.name)
        if vl_in_sc is None or vl_in_sc.as_pointer() != view_layer.as_pointer():
            view_layer = None

    if view_layer is None and ctx_scene == scene and ctx_vl is not None:
        vl_in_sc = scene.view_layers.get(ctx_vl.name)
        if vl_in_sc is not None and vl_in_sc.as_pointer() == ctx_vl.as_pointer():
            view_layer = ctx_vl

    if view_layer is None and ctx_win is not None and ctx_win.scene == scene and ctx_win.view_layer is not None:
        view_layer = ctx_win.view_layer

    if view_layer is None and wm is not None:
        for win in wm.windows:
            if win.scene == scene and win.view_layer is not None:
                view_layer = win.view_layer
                break

    if view_layer is None and len(scene.view_layers) > 0:
        view_layer = scene.view_layers[0]

    return wm, scene, view_layer


def _resolve_pending_target(target: _PendingTarget | None):
    if target is None:
        return None, None

    scene = None
    if target.scene_uid != 0:
        for candidate in bpy.data.scenes:
            if counting.get_id_session_uid(candidate) == target.scene_uid:
                scene = candidate
                break
    elif target.scene_name:
        scene = bpy.data.scenes.get(target.scene_name)

    if scene is None:
        return None, None

    view_layer = scene.view_layers.get(target.view_layer_name)
    if view_layer is None:
        return None, None
    if target.view_layer_ptr != 0 and view_layer.as_pointer() != target.view_layer_ptr:
        return None, None

    return scene, view_layer


def _can_auto_update(scene, wm) -> bool:
    if scene is None or wm is None:
        return False
    settings = getattr(scene, "epc_settings", None)
    wm_state = getattr(wm, "epc_state", None)
    if settings is None or wm_state is None:
        return False
    return bool(settings.auto_update and not wm_state.auto_paused)


def _tag_redraw_view3d(wm) -> None:
    if wm is None:
        return
    for win in wm.windows:
        screen = win.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# Headless (-b) runs have no real window layout, so the timer skips the window check
# there unless a test turns it on.
_force_timer_window_check = False


def _timer_target_still_shown(target, wm) -> bool:
    if bpy.app.background and not _force_timer_window_check:
        return True
    return is_target_shown_in_windows(target, wm=wm)


def _timer_tick() -> float | None:
    """Debounced timer callback; waits until scene activity settles before recounting."""
    global _pending_dirty, _pending_target
    if not _pending_dirty:
        return None
    now = time.monotonic()
    remaining = _pending_deadline - now
    if remaining > 0.005:
        return remaining
    target = _pending_target
    _pending_dirty = False
    _pending_target = None
    if props.is_syncing() or target is None:
        return None
    wm, _, _ = _resolve_schedule_target()
    scene, view_layer = _resolve_pending_target(target)
    if scene is None or view_layer is None or not _can_auto_update(scene, wm):
        return None
    if not _timer_target_still_shown(target, wm):
        # The window that showed the target was closed or switched before the deadline;
        # do not overwrite the shared list with a scene nobody is looking at.
        return None
    props.sync_wm_state(scene=scene, view_layer=view_layer, is_auto=True)
    _tag_redraw_view3d(wm)
    return None


def cancel_pending_refresh() -> bool:
    """Cancel any pending debounced auto-refresh without unregistering the timer callback."""
    global _pending_deadline, _pending_dirty, _pending_target
    had_pending = _pending_dirty or (_pending_target is not None)
    _pending_dirty = False
    _pending_target = None
    _pending_deadline = 0.0
    return had_pending


def is_target_shown_in_windows(
    target: _PendingTarget | None,
    wm=None,
    *,
    windows=None,
) -> bool:
    """Return True if at least one window currently displays target's (scene, view_layer)."""
    scene, view_layer = _resolve_pending_target(target)
    if scene is None or view_layer is None:
        return False

    if windows is not None:
        win_list = list(windows)
    else:
        if wm is None:
            wm = getattr(bpy.context, "window_manager", None)
            if wm is None and bpy.data.window_managers:
                wm = bpy.data.window_managers[0]
        win_list = list(wm.windows) if wm is not None else []

    if not win_list:
        ctx_scene = getattr(bpy.context, "scene", None)
        ctx_vl = getattr(bpy.context, "view_layer", None)
        return bool(
            ctx_scene == scene
            and ctx_vl is not None
            and ctx_vl.as_pointer() == view_layer.as_pointer()
        )

    vl_ptr = view_layer.as_pointer()
    for win in win_list:
        if win is None or getattr(win, "scene", None) != scene:
            continue
        win_vl = getattr(win, "view_layer", None)
        if win_vl is None:
            continue
        win_vl_ptr_fn = getattr(win_vl, "as_pointer", None)
        if win_vl_ptr_fn is not None:
            if win_vl_ptr_fn() == vl_ptr:
                return True
        elif win_vl == view_layer:
            return True
    return False


def cancel_unshown_pending_refresh(wm=None, *, windows=None) -> bool:
    """Cancel the pending auto-refresh if no window currently displays its target."""
    if not _pending_dirty and _pending_target is None:
        return False
    if is_target_shown_in_windows(_pending_target, wm=wm, windows=windows):
        return False
    return cancel_pending_refresh()


def cancel_pending_for_manual_count(scene, view_layer, wm=None, *, windows=None) -> bool:
    """After a manual count of (scene, view_layer), cancel a reservation it supersedes.

    The pending refresh is cancelled when it targets the same scene and view layer, or
    when no window displays its target. A reservation for another window's scene is kept.
    """
    if not _pending_dirty and _pending_target is None:
        return False
    p_scene, p_vl = _resolve_pending_target(_pending_target)
    if p_scene is None or p_vl is None:
        return cancel_pending_refresh()
    if (
        scene is not None
        and view_layer is not None
        and p_scene == scene
        and p_vl.as_pointer() == view_layer.as_pointer()
    ):
        return cancel_pending_refresh()
    return cancel_unshown_pending_refresh(wm=wm, windows=windows)


def stop_timer() -> None:
    cancel_pending_refresh()
    if bpy.app.timers.is_registered(_timer_tick):
        try:
            bpy.app.timers.unregister(_timer_tick)
        except ValueError:
            pass


def is_timer_registered() -> bool:
    return bool(bpy.app.timers.is_registered(_timer_tick))


def schedule_auto_refresh(
    *,
    scene=None,
    view_layer=None,
    depsgraph=None,
    delay: float | None = None,
    defer: bool | None = None,
) -> None:
    """Schedule a debounced recount for a specific (scene, view_layer) target.

    In GUI mode, counting is deferred to `_timer_tick` after `delay` seconds of quiet time.
    In headless background mode (`bpy.app.background`), Blender's WM timer loop does not
    tick during synchronous `--python` execution, so `_timer_tick` is registered (allowing
    timer lifecycle verification) AND the recount runs immediately unless `defer=True`.
    """
    global _pending_deadline, _pending_dirty, _pending_target
    if props.is_syncing():
        return
    wm, target_scene, target_vl = _resolve_schedule_target(
        scene=scene,
        view_layer=view_layer,
        depsgraph=depsgraph,
    )
    if target_vl is None or not _can_auto_update(target_scene, wm):
        return

    interval = (
        float(delay)
        if delay is not None
        else float(target_scene.epc_settings.update_interval)
    )
    interval = max(0.01, interval)
    _pending_target = _PendingTarget(
        scene_uid=counting.get_id_session_uid(target_scene),
        scene_name=target_scene.name,
        view_layer_name=target_vl.name,
        view_layer_ptr=target_vl.as_pointer(),
    )
    _pending_deadline = time.monotonic() + interval
    _pending_dirty = True

    if not bpy.app.timers.is_registered(_timer_tick):
        bpy.app.timers.register(_timer_tick, first_interval=interval)

    should_defer = (not bpy.app.background) if defer is None else bool(defer)
    if not should_defer:
        _pending_dirty = False
        _pending_target = None
        props.sync_wm_state(
            scene=target_scene,
            view_layer=target_vl,
            depsgraph=depsgraph,
            is_auto=True,
        )


def _subscribe_msgbus() -> None:
    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.Window, "scene"),
        owner=_MSGBUS_OWNER,
        args=(),
        notify=_on_window_scene_changed,
    )
    try:
        bpy.msgbus.subscribe_rna(
            key=(bpy.types.Window, "view_layer"),
            owner=_MSGBUS_OWNER,
            args=(),
            notify=_on_window_scene_changed,
        )
    except Exception:
        pass


def _on_window_scene_changed() -> None:
    if props.is_syncing():
        return
    wm, active_scene, active_vl = _resolve_schedule_target()
    props.invalidate_deleted_view_layer(wm)
    cancel_unshown_pending_refresh(wm=wm)
    if _can_auto_update(active_scene, wm):
        schedule_auto_refresh(
            scene=active_scene,
            view_layer=active_vl,
            delay=0.05,
        )
    _tag_redraw_view3d(wm)


@persistent
def on_depsgraph_update_post(scene, depsgraph=None, *_args) -> None:
    if props.is_syncing():
        return
    wm, active_scene, _ = _resolve_schedule_target()
    if wm is None:
        return
    props.invalidate_deleted_view_layer(wm)

    dg = depsgraph if isinstance(depsgraph, bpy.types.Depsgraph) else None
    event_scene = dg.scene if dg is not None else scene
    view_layer = dg.view_layer if dg is not None else None
    if active_scene is not None and event_scene is not None and event_scene != active_scene:
        if bpy.app.background or not any(
            w.scene == event_scene and (view_layer is None or w.view_layer == view_layer)
            for w in wm.windows
        ):
            return

    schedule_auto_refresh(
        scene=event_scene,
        view_layer=view_layer,
        depsgraph=dg,
    )


@persistent
def on_undo_or_redo_post(scene=None, *_args) -> None:
    if props.is_syncing():
        return
    wm, active_scene, active_vl = _resolve_schedule_target()
    props.invalidate_deleted_view_layer(wm)
    target_scene = active_scene if active_scene is not None else scene
    target_vl = active_vl if target_scene == active_scene else None
    if not _can_auto_update(target_scene, wm):
        cancel_pending_refresh()
        return
    schedule_auto_refresh(
        scene=target_scene,
        view_layer=target_vl,
        delay=0.05,
    )


@persistent
def on_load_post(*_args) -> None:
    stop_timer()
    props.reset_wm_state()
    _subscribe_msgbus()
    wm, active_scene, active_vl = _resolve_schedule_target()
    if _can_auto_update(active_scene, wm):
        schedule_auto_refresh(
            scene=active_scene,
            view_layer=active_vl,
            delay=0.05,
        )


def register_handlers() -> None:
    if on_depsgraph_update_post not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph_update_post)
    if on_undo_or_redo_post not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(on_undo_or_redo_post)
    if on_undo_or_redo_post not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(on_undo_or_redo_post)
    if on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load_post)
    _subscribe_msgbus()
    if not bpy.app.background:
        schedule_auto_refresh(delay=0.05)


def unregister_handlers() -> None:
    stop_timer()
    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
    if on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load_post)
    if on_undo_or_redo_post in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(on_undo_or_redo_post)
    if on_undo_or_redo_post in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(on_undo_or_redo_post)
    if on_depsgraph_update_post in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph_update_post)
