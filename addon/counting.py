# SPDX-License-Identifier: GPL-3.0-or-later
"""UI-independent polygon counting, instance aggregation, caching, and budget checks."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import bmesh
import bpy

SCOPE_VISIBLE = "VISIBLE"
SCOPE_SELECTED = "SELECTED"
SCOPE_SCENE = "SCENE"
SCOPE_COLLECTION = "COLLECTION"

BASIS_EVALUATED = "EVALUATED"
BASIS_ORIGINAL = "ORIGINAL"

SORT_TRIS = "TRIS"
SORT_VERTS = "VERTS"
SORT_FACES = "FACES"
SORT_NAME = "NAME"

STATUS_NONE = "NONE"
STATUS_OK = "OK"
STATUS_WARNING = "WARNING"
STATUS_OVER = "OVER"
STATUS_UNEVALUATED = "UNEVALUATED"
STATUS_INCOMPLETE = "INCOMPLETE"
STATUS_COUNT_ERROR = "COUNT_ERROR"

EVAL_CONVERTIBLE_TYPES = frozenset({"CURVE", "SURFACE", "FONT", "META"})
COUNTABLE_EVAL_TYPES = frozenset({"MESH", "CURVE", "SURFACE", "FONT", "META"})

_BUCKET_EVAL = 0
_BUCKET_UNEVAL = 1
_BUCKET_ERROR = 2

_INT32_MIN = -2_147_483_648
_INT32_MAX = 2_147_483_647
_UINT32_MOD = 4_294_967_296


def get_id_session_uid(id_block) -> int:
    """Return a non-zero signed 32-bit int for ID.session_uid, or 0 if unavailable."""
    if id_block is None:
        return 0
    raw = getattr(id_block, "session_uid", 0)
    if not raw:
        return 0
    uid = int(raw)
    if _INT32_MIN <= uid <= _INT32_MAX:
        return uid
    wrapped = ((uid - _INT32_MIN) % _UINT32_MOD) + _INT32_MIN
    return wrapped if wrapped != 0 else 1


@dataclass(frozen=True)
class MeshCounts:
    tris: int
    verts: int
    faces: int
    edges: int


@dataclass(frozen=True)
class ObjectIdentity:
    name: str
    name_full: str = ""
    library_path: str = ""
    is_linked: bool = False
    session_uid: int = 0
    strict_library: bool = True


@dataclass
class RowRecord:
    object_name: str
    object_name_full: str
    library_path: str
    is_linked: bool
    object_session_uid: int
    display_name: str
    fallback_object_name: str
    fallback_object_name_full: str
    fallback_library_path: str
    fallback_is_linked: bool
    fallback_session_uid: int
    object_type: str
    collections_label: str
    instance_count: int
    has_instances: bool
    tris: int
    unit_tris: int
    verts: int
    faces: int
    edges: int
    share_pct: float
    budget_tris: int
    budget_pct: float
    budget_status: str
    is_hidden: bool
    is_unevaluated: bool
    has_error: bool
    error_message: str


@dataclass
class SceneCountResult:
    all_rows: list[RowRecord]
    rows: list[RowRecord]
    object_count: int
    total_tris: int
    total_verts: int
    total_faces: int
    total_edges: int
    unevaluated_count: int
    unevaluated_tris: int
    error_count: int
    tris_budget_status: str
    verts_budget_status: str
    overall_status: str
    elapsed_ms: float


class _RowAccumulator:
    __slots__ = (
        "obj",
        "direct_seen",
        "distinct_inst_copies",
        "single_unit_tris",
        "tris",
        "verts",
        "faces",
        "edges",
        "fallback_ident",
        "fallback_selectable",
        "is_hidden",
        "is_unevaluated",
        "has_error",
        "error_message",
    )

    def __init__(self, obj, *, is_hidden: bool = False, is_unevaluated: bool = False):
        self.obj = obj
        self.direct_seen = False
        self.distinct_inst_copies = 0
        self.single_unit_tris: int | None = None
        self.tris = 0
        self.verts = 0
        self.faces = 0
        self.edges = 0
        self.fallback_ident: ObjectIdentity | None = None
        self.fallback_selectable = False
        self.is_hidden = is_hidden
        self.is_unevaluated = is_unevaluated
        self.has_error = False
        self.error_message = ""


def count_mesh_datablock(mesh) -> MeshCounts:
    """Count triangles in O(1) via len(loops) - 2 * len(polygons) without triangulating."""
    faces = len(mesh.polygons)
    loops = len(mesh.loops)
    tris = max(0, loops - 2 * faces)
    return MeshCounts(
        tris=tris,
        verts=len(mesh.vertices),
        faces=faces,
        edges=len(mesh.edges),
    )


def count_edit_bmesh(mesh) -> MeshCounts:
    """Count an active Edit Mode mesh via bmesh.from_edit_mesh (never free this BMesh)."""
    bm = bmesh.from_edit_mesh(mesh)
    tris = sum(max(0, len(f.verts) - 2) for f in bm.faces)
    return MeshCounts(
        tris=tris,
        verts=len(bm.verts),
        faces=len(bm.faces),
        edges=len(bm.edges),
    )


def is_mesh_in_editmode(obj) -> bool:
    if obj is None or obj.type != "MESH":
        return False
    if obj.mode == "EDIT":
        return True
    data = obj.data
    return bool(data is not None and getattr(data, "is_editmode", False))


def judge_budget(value: int, budget: int, warning_threshold: int) -> str:
    """Judge value against budget using exact integer arithmetic."""
    if budget <= 0:
        return STATUS_NONE
    if value > budget:
        return STATUS_OVER
    if value * 100 >= budget * warning_threshold:
        return STATUS_WARNING
    return STATUS_OK


def is_budget_editable(obj) -> bool:
    """Return False for linked library objects, library overrides, or read-only IDs."""
    if obj is None:
        return False
    if obj.library is not None or obj.override_library is not None:
        return False
    props = getattr(obj, "epc_props", None)
    if props is None:
        return False
    if hasattr(props, "is_property_readonly") and props.is_property_readonly("max_tris"):
        return False
    return True


def get_object_budget(obj) -> int:
    if obj is None:
        return 0
    props = getattr(obj, "epc_props", None)
    if props is None:
        return 0
    try:
        return max(0, int(props.max_tris))
    except Exception:
        return 0


def build_collection_labels() -> dict[int, str]:
    """Map object pointers to their "; "-joined, sorted collection names in one pass.

    Equivalent to reading `Object.users_collection` per object, which rescans every
    collection on each access and dominated recount time in scenes with many objects.
    """
    names: dict[int, list[str]] = {}
    collections = list(bpy.data.collections)
    collections.extend(sc.collection for sc in bpy.data.scenes)
    for coll in collections:
        coll_name = coll.name
        for obj in iter_objects(coll.objects):
            names.setdefault(obj.as_pointer(), []).append(coll_name)
    return {ptr: "; ".join(sorted(items)) for ptr, items in names.items()}


def make_object_identity(obj) -> ObjectIdentity:
    if obj is None:
        return ObjectIdentity(name="", strict_library=False)
    lib = getattr(obj, "library", None)
    return ObjectIdentity(
        name=obj.name,
        name_full=getattr(obj, "name_full", obj.name),
        library_path=(getattr(lib, "filepath", "") or "") if lib is not None else "",
        is_linked=(lib is not None),
        session_uid=get_id_session_uid(obj),
        strict_library=True,
    )


def matches_object_identity(obj, ident: ObjectIdentity) -> bool:
    if obj is None:
        return False
    if ident.session_uid != 0:
        return get_id_session_uid(obj) == ident.session_uid
    if not ident.name or obj.name != ident.name:
        return False
    if not ident.strict_library:
        return True
    lib = getattr(obj, "library", None)
    obj_linked = lib is not None
    if obj_linked != ident.is_linked:
        return False
    if ident.is_linked:
        lib_path = (getattr(lib, "filepath", "") or "") if lib is not None else ""
        if ident.library_path and lib_path != ident.library_path:
            try:
                norm_obj = os.path.normpath(bpy.path.abspath(lib_path))
                norm_ident = os.path.normpath(bpy.path.abspath(ident.library_path))
                if norm_obj != norm_ident:
                    return False
            except Exception:
                return False
    if ident.name_full and getattr(obj, "name_full", obj.name) != ident.name_full:
        return False
    return True


def iter_objects(objects):
    """Yield non-None Object datablocks from an RNA object collection or iterable."""
    if objects is None:
        return
    for obj in objects:
        if obj is not None:
            yield obj


def iter_view_layer_objects(view_layer):
    """Yield non-None objects in view_layer.objects (may contain None right after deletion)."""
    if view_layer is None:
        return
    for obj in view_layer.objects:
        if obj is not None:
            yield obj


def collect_view_layer_ptrs(view_layer) -> set[int]:
    """Return pointers of all non-None objects currently in view_layer.objects."""
    if view_layer is None:
        return set()
    return {obj.as_pointer() for obj in view_layer.objects if obj is not None}


def find_object_by_identity(objects, ident: ObjectIdentity):
    if objects is None or (not ident.name and ident.session_uid == 0):
        return None
    for obj in iter_objects(objects):
        if matches_object_identity(obj, ident):
            return obj
    return None


def is_visible_in_view_layer(
    obj,
    view_layer,
    *,
    view_layer_ptrs: set[int] | None = None,
) -> bool:
    if obj is None or view_layer is None:
        return False
    ptr = obj.as_pointer()
    if view_layer_ptrs is not None:
        if ptr not in view_layer_ptrs:
            return False
    else:
        if not any(o.as_pointer() == ptr for o in iter_view_layer_objects(view_layer)):
            return False
    try:
        return bool(obj.visible_get(view_layer=view_layer))
    except Exception:
        return False


def _has_selectable_layer_collection(layer_coll, obj_ptr: int) -> bool:
    if (
        layer_coll.exclude
        or layer_coll.hide_viewport
        or getattr(layer_coll, "hide_select", False)
    ):
        return False
    coll = layer_coll.collection
    if coll.hide_viewport or coll.hide_select:
        return False
    if any(o.as_pointer() == obj_ptr for o in iter_objects(coll.objects)):
        return True
    return any(
        _has_selectable_layer_collection(child, obj_ptr)
        for child in layer_coll.children
    )


def check_object_instance_selectable(
    obj,
    scene,
    view_layer,
    *,
    view_layer_ptrs: set[int] | None = None,
) -> tuple[object | None, str]:
    """Check whether a specific Object datablock instance can be selected in view_layer."""
    if obj is None or view_layer is None:
        return None, "Object '{name}' is not in the active view layer"
    ptr = obj.as_pointer()
    in_vl = (
        ptr in view_layer_ptrs
        if view_layer_ptrs is not None
        else any(o.as_pointer() == ptr for o in iter_view_layer_objects(view_layer))
    )
    if not in_vl:
        if scene is not None and any(o.as_pointer() == ptr for o in iter_objects(scene.objects)):
            return None, "Object '{name}' is in an excluded collection"
        return None, "Object '{name}' is not in the active view layer"
    if not is_visible_in_view_layer(obj, view_layer, view_layer_ptrs=view_layer_ptrs):
        return None, "Object '{name}' is hidden"
    if obj.hide_select:
        return None, "Object '{name}' is marked unselectable"
    if not _has_selectable_layer_collection(view_layer.layer_collection, ptr):
        return None, "Collection containing '{name}' is marked unselectable"
    return obj, ""


def check_object_selectable(
    target_id: ObjectIdentity | str,
    scene,
    view_layer,
) -> tuple[object | None, str]:
    """Check whether target_id can be selected in view_layer without mutating selection.

    Returns (obj, "") when selectable, or (None, reason_template) where reason_template
    is an English translation key taking `{name}`.
    """
    if isinstance(target_id, ObjectIdentity):
        ident = target_id
    elif isinstance(target_id, str):
        ident = ObjectIdentity(name=target_id, strict_library=False)
    else:
        return None, "Object '{name}' is not in the active view layer"

    if (not ident.name and ident.session_uid == 0) or view_layer is None:
        return None, "Object '{name}' is not in the active view layer"

    obj = find_object_by_identity(view_layer.objects, ident)
    if obj is None:
        if scene is not None:
            if find_object_by_identity(scene.objects, ident) is not None:
                return None, "Object '{name}' is in an excluded collection"
            return None, "Object '{name}' no longer exists"
        return None, "Object '{name}' is not in the active view layer"

    return check_object_instance_selectable(obj, scene, view_layer)


def _has_active_geonodes(obj) -> bool:
    for mod in getattr(obj, "modifiers", ()):
        if (
            mod.type == "NODES"
            and mod.show_viewport
            and getattr(mod, "node_group", None) is not None
        ):
            return True
    return False


def _geonodes_has_evaluated_instances(obj_eval) -> bool:
    """Return True if an evaluated object's GeometrySet contains un-realized instances."""
    eval_geom_fn = getattr(obj_eval, "evaluated_geometry", None)
    if eval_geom_fn is None:
        return True
    geom_set = eval_geom_fn()
    if geom_set is None:
        return False
    return geom_set.instances_pointcloud() is not None


def _has_active_particle_modifier(obj) -> bool:
    psystems = getattr(obj, "particle_systems", None)
    if not psystems:
        return False
    for mod in getattr(obj, "modifiers", ()):
        if mod.type == "PARTICLE_SYSTEM" and mod.show_viewport:
            return True
    return False


def _iter_active_particle_settings(obj):
    psystems = getattr(obj, "particle_systems", None)
    if not psystems:
        return
    active_psys_ptrs: set[int] = set()
    has_psys_mod = False
    for mod in getattr(obj, "modifiers", ()):
        if mod.type == "PARTICLE_SYSTEM":
            has_psys_mod = True
            if mod.show_viewport:
                ps = getattr(mod, "particle_system", None)
                if ps is not None:
                    active_psys_ptrs.add(ps.as_pointer())
    if has_psys_mod and not active_psys_ptrs:
        return
    for ps in psystems:
        if active_psys_ptrs and ps.as_pointer() not in active_psys_ptrs:
            continue
        pset = getattr(ps, "settings", None)
        if pset is not None:
            yield pset


def _has_active_particle_instancer(obj) -> bool:
    for pset in _iter_active_particle_settings(obj):
        if getattr(pset, "render_type", "NONE") in {"OBJECT", "COLLECTION"}:
            return True
    return False


def _should_show_object_self(obj, depsgraph=None) -> bool:
    inst_type = getattr(obj, "instance_type", "NONE")
    if inst_type == "NONE" and not _has_active_particle_modifier(obj):
        return True
    mode = getattr(depsgraph, "mode", "VIEWPORT") if depsgraph is not None else "VIEWPORT"
    if mode == "RENDER":
        return bool(getattr(obj, "show_instancer_for_render", True))
    return bool(getattr(obj, "show_instancer_for_viewport", True))


def _partition_collection_members(coll) -> tuple[list, set[int]]:
    """Return (unique_objects, active_in_collection_ptrs) across `coll` and its subcollections."""
    all_objs: list = []
    seen_all: set[int] = set()
    active_ptrs: set[int] = set()
    visited_states: set[tuple[int, bool]] = set()

    def _walk(c, parent_active: bool) -> None:
        state_key = (c.as_pointer(), parent_active)
        if state_key in visited_states:
            return
        visited_states.add(state_key)
        here_active = parent_active and not bool(getattr(c, "hide_viewport", False))
        for o in iter_objects(c.objects):
            o_ptr = o.as_pointer()
            if o_ptr not in seen_all:
                seen_all.add(o_ptr)
                all_objs.append(o)
            if here_active and not bool(getattr(o, "hide_viewport", False)):
                active_ptrs.add(o_ptr)
        for child_c in c.children:
            _walk(child_c, here_active)

    _walk(coll, True)
    return all_objs, active_ptrs


def _collect_instanced_asset_ptrs(
    scope_objects,
    *,
    placed_instance_objs=(),
    view_layer=None,
    vl_ptrs: set[int] | None = None,
    depsgraph=None,
) -> set[int]:
    """Return pointers of objects actually placed as instances in scope.

    Sources: objects placed per depsgraph.object_instances (and their instancers), plus
    members of collection instancers in scope. Hidden members of a collection instancer
    are counted by `_expand_unexpanded_collection_instance`, so they are included here
    to avoid listing them twice.
    """
    member_ptrs: set[int] = set()
    visited_colls: set[int] = set()
    visited_objs: set[int] = set()

    def _visit_obj(obj) -> None:
        if obj is None:
            return
        orig = getattr(obj, "original", None) or obj
        o_ptr = orig.as_pointer()
        member_ptrs.add(o_ptr)
        if o_ptr in visited_objs:
            return
        visited_objs.add(o_ptr)
        if (
            getattr(orig, "instance_type", "NONE") == "COLLECTION"
            and orig.instance_collection is not None
        ):
            _visit_coll(orig.instance_collection)

    def _visit_coll(coll) -> None:
        if coll is None:
            return
        orig_coll = getattr(coll, "original", None) or coll
        c_ptr = orig_coll.as_pointer()
        if c_ptr in visited_colls:
            return
        visited_colls.add(c_ptr)
        for o in iter_objects(orig_coll.all_objects):
            _visit_obj(o)

    def _mark_intermediate_instancer(obj, seen: set[int]) -> None:
        # A collection-instance Empty used inside a Geometry Nodes instance tree can be
        # absent from depsgraph.object_instances (e.g. show_instancer_for_viewport=False);
        # only its leaf objects are listed. Mark the Empty itself (and nested Empties that
        # Blender expands) so it is not expanded again as an unevaluated standalone row.
        # Mesh members are not marked here: placed ones are already in object_instances.
        orig = getattr(obj, "original", None) or obj
        o_ptr = orig.as_pointer()
        if o_ptr in seen:
            return
        seen.add(o_ptr)
        if (
            getattr(orig, "instance_type", "NONE") != "COLLECTION"
            or orig.instance_collection is None
        ):
            return
        member_ptrs.add(o_ptr)
        members, active_ptrs = _partition_collection_members(orig.instance_collection)
        for m in members:
            if m.as_pointer() in active_ptrs:
                _mark_intermediate_instancer(m, seen)

    def _visit_used_geom_refs(geom_set, seen_objs: set[int], depth: int = 0) -> None:
        if geom_set is None or depth > 16:
            return
        try:
            refs = list(geom_set.instance_references() or ())
            pc = geom_set.instances_pointcloud()
        except Exception:
            return
        if not refs or pc is None:
            return
        used = None
        try:
            attr = pc.attributes.get(".reference_index")
            if attr is not None:
                used = {d.value for d in attr.data}
        except Exception:
            used = None
        for idx, ref in enumerate(refs):
            if used is not None and idx not in used:
                continue
            if isinstance(ref, bpy.types.Object):
                _mark_intermediate_instancer(ref, seen_objs)
            elif isinstance(ref, bpy.types.Collection):
                members, active_ptrs = _partition_collection_members(ref)
                for m in members:
                    if m.as_pointer() in active_ptrs:
                        _mark_intermediate_instancer(m, seen_objs)
            elif hasattr(ref, "instance_references"):
                _visit_used_geom_refs(ref, seen_objs, depth + 1)

    # Only the placed objects themselves: leaves of a placed collection Empty are listed
    # in object_instances on their own, and its hidden members are not placed at all.
    for obj in placed_instance_objs:
        if obj is not None:
            member_ptrs.add((getattr(obj, "original", None) or obj).as_pointer())

    if depsgraph is not None and view_layer is not None:
        seen_intermediate: set[int] = set()
        for o in iter_objects(scope_objects):
            if not _has_active_geonodes(o):
                continue
            if not is_visible_in_view_layer(o, view_layer, view_layer_ptrs=vl_ptrs):
                continue
            try:
                o_eval = o.evaluated_get(depsgraph)
                if o_eval is None or not getattr(o_eval, "is_evaluated", False):
                    continue
                _visit_used_geom_refs(o_eval.evaluated_geometry(), seen_intermediate)
            except Exception:
                continue

    # Members may be handed over to an Empty only if count_scene really expands that Empty.
    # Excluded Empties that are placed by another instancer are skipped there, so their
    # hidden members must stay standalone unevaluated rows.
    placed_ptrs = frozenset(member_ptrs)
    for o in iter_objects(scope_objects):
        if (
            getattr(o, "instance_type", "NONE") == "COLLECTION"
            and o.instance_collection is not None
        ):
            o_ptr = o.as_pointer()
            if vl_ptrs is not None and o_ptr not in vl_ptrs and o_ptr in placed_ptrs:
                continue
            _visit_coll(o.instance_collection)

        # Geometry Nodes / particle / vertex-face instances are not inferred from node
        # inputs or GeometrySet.instance_references(): a visible instancer's real
        # placements are already in `placed_instance_objs` (depsgraph.object_instances).
        # References that Blender does not place (unused references, collection members
        # hidden with hide_viewport) must stay standalone unevaluated rows.

    return member_ptrs


def _gather_original_candidates(
    scene,
    view_layer,
    scope: str,
    target_collection,
    view_layer_ptrs: set[int] | None = None,
) -> list:
    vl_ptrs = (
        view_layer_ptrs
        if view_layer_ptrs is not None
        else collect_view_layer_ptrs(view_layer)
    )
    if scope == SCOPE_VISIBLE:
        return [
            o for o in iter_view_layer_objects(view_layer)
            if o.type == "MESH" and is_visible_in_view_layer(o, view_layer, view_layer_ptrs=vl_ptrs)
        ]
    if scope == SCOPE_SELECTED:
        return [
            o for o in iter_view_layer_objects(view_layer)
            if o.type == "MESH"
            and is_visible_in_view_layer(o, view_layer, view_layer_ptrs=vl_ptrs)
            and o.select_get(view_layer=view_layer)
        ]
    if scope == SCOPE_COLLECTION:
        if target_collection is None:
            return []
        result = []
        seen: set[int] = set()
        for o in iter_objects(target_collection.all_objects):
            ptr = o.as_pointer()
            if ptr in seen:
                continue
            seen.add(ptr)
            if o.type == "MESH":
                result.append(o)
        return result
    # SCOPE_SCENE
    if scene is None:
        return []
    return [o for o in iter_objects(scene.objects) if o.type == "MESH"]


def _count_base_mesh_cached(
    obj,
    direct_mesh_cache: dict[int, tuple[object, MeshCounts]],
    mesh_counter,
) -> MeshCounts:
    mesh = obj.data
    if mesh is None:
        raise RuntimeError("Object has no mesh data")
    key = mesh.as_pointer()
    cached = direct_mesh_cache.get(key)
    if cached is not None:
        return cached[1]
    if mesh_counter is not None:
        counts = mesh_counter(obj, mesh, False)
    elif is_mesh_in_editmode(obj):
        counts = count_edit_bmesh(mesh)
    else:
        counts = count_mesh_datablock(mesh)
    direct_mesh_cache[key] = (mesh, counts)
    return counts


def _count_eval_object_cached(
    inst_obj,
    orig_source,
    is_anon_gn_prim: bool,
    direct_mesh_cache: dict[int, tuple[object, MeshCounts]],
    converted_obj_cache: dict[int, tuple[object, MeshCounts | None]],
    mesh_counter,
) -> MeshCounts | None:
    obj_type = inst_obj.type
    if obj_type not in COUNTABLE_EVAL_TYPES:
        return None

    # Fast path (4.6 & 9 R1): MESH in Object Mode reads obj_eval.data directly.
    if obj_type == "MESH" and (is_anon_gn_prim or not is_mesh_in_editmode(orig_source)):
        mesh = inst_obj.data
        if mesh is not None and isinstance(mesh, bpy.types.Mesh):
            mkey = mesh.as_pointer()
            cached = direct_mesh_cache.get(mkey)
            if cached is not None:
                return cached[1]
            counts = (
                mesh_counter(orig_source, mesh, True)
                if mesh_counter is not None
                else count_mesh_datablock(mesh)
            )
            direct_mesh_cache[mkey] = (mesh, counts)
            return counts

    # Slow path: MESH in Edit Mode (R1) or CURVE / SURFACE / FONT / META (4.6).
    okey = orig_source.as_pointer() if (orig_source is not None and not is_anon_gn_prim) else None
    if okey is not None and okey in converted_obj_cache:
        return converted_obj_cache[okey][1]

    temp_mesh = inst_obj.to_mesh()
    try:
        if temp_mesh is None:
            if obj_type == "MESH":
                raise RuntimeError("Failed to evaluate mesh")
            result = None
        else:
            result = (
                mesh_counter(orig_source, temp_mesh, True)
                if mesh_counter is not None
                else count_mesh_datablock(temp_mesh)
            )
    finally:
        inst_obj.to_mesh_clear()

    if okey is not None:
        converted_obj_cache[okey] = (orig_source, result)
    return result


def count_scene(
    scene,
    view_layer,
    depsgraph,
    *,
    scope: str = SCOPE_VISIBLE,
    target_collection=None,
    basis: str = BASIS_EVALUATED,
    sort_by: str = SORT_TRIS,
    filter_name: str = "",
    filter_budget_only: bool = False,
    max_tris: int = 10000,
    max_verts: int = 0,
    warning_threshold: int = 80,
    mesh_counter=None,
) -> SceneCountResult:
    """Count objects in scope without mutating any mesh, object, or Undo state."""
    t0 = time.perf_counter()

    # Keep mesh/object references alive for the duration of this call so pointers stay unique.
    direct_mesh_cache: dict[int, tuple[object, MeshCounts]] = {}
    converted_obj_cache: dict[int, tuple[object, MeshCounts | None]] = {}
    accumulators: dict[tuple[int, int], _RowAccumulator] = {}
    order_keys: list[tuple[int, int]] = []
    vl_ptrs: set[int] = collect_view_layer_ptrs(view_layer)

    def get_acc(
        obj,
        bucket: int = _BUCKET_EVAL,
        *,
        is_hidden: bool = False,
        is_unevaluated: bool = False,
    ) -> _RowAccumulator:
        key = (obj.as_pointer(), bucket)
        acc = accumulators.get(key)
        if acc is None:
            acc = _RowAccumulator(obj, is_hidden=is_hidden, is_unevaluated=is_unevaluated)
            accumulators[key] = acc
            order_keys.append(key)
        return acc

    if basis == BASIS_ORIGINAL:
        candidates = _gather_original_candidates(
            scene,
            view_layer,
            scope,
            target_collection,
            view_layer_ptrs=vl_ptrs,
        )
        for obj in candidates:
            hidden = not is_visible_in_view_layer(obj, view_layer, view_layer_ptrs=vl_ptrs)
            acc = get_acc(obj, _BUCKET_EVAL, is_hidden=hidden, is_unevaluated=False)
            acc.direct_seen = True
            try:
                counts = _count_base_mesh_cached(obj, direct_mesh_cache, mesh_counter)
                acc.single_unit_tris = counts.tris
                acc.tris = counts.tris
                acc.verts = counts.verts
                acc.faces = counts.faces
                acc.edges = counts.edges
            except Exception as exc:
                acc.has_error = True
                acc.error_message = f"{type(exc).__name__}: {exc}"
    else:
        coll_ptrs: set[int] = (
            {o.as_pointer() for o in iter_objects(target_collection.all_objects)}
            if (scope == SCOPE_COLLECTION and target_collection is not None)
            else set()
        )
        eval_direct_seen_ptrs: set[int] = set()
        eval_inst_source_objs: dict[int, object] = {}
        suppressed_self_ptrs: set[int] = set()
        expanded_instancer_ptrs: set[int] = set()

        def in_eval_scope(judge_obj) -> bool:
            if judge_obj is None:
                return False
            if scope == SCOPE_SCENE:
                return True
            if scope == SCOPE_VISIBLE:
                return is_visible_in_view_layer(judge_obj, view_layer, view_layer_ptrs=vl_ptrs)
            if scope == SCOPE_SELECTED:
                return (
                    is_visible_in_view_layer(judge_obj, view_layer, view_layer_ptrs=vl_ptrs)
                    and bool(judge_obj.select_get(view_layer=view_layer))
                )
            if scope == SCOPE_COLLECTION:
                if target_collection is None:
                    return False
                return judge_obj.as_pointer() in coll_ptrs
            return False

        # Single pass over depsgraph.object_instances (4.3).
        for inst in depsgraph.object_instances:
            inst_obj = inst.object
            if inst_obj is None:
                continue
            is_inst = bool(inst.is_instance)
            parent_eval = inst.parent if is_inst else None
            parent_orig = parent_eval.original if parent_eval is not None else None
            inst_orig = inst_obj.original
            judge_obj = parent_orig if (is_inst and parent_orig is not None) else inst_orig

            is_anon_gn_prim = bool(
                is_inst
                and parent_orig is not None
                and (
                    inst_orig is None
                    or getattr(inst_orig, "is_evaluated", False)
                    or inst_orig.as_pointer() == parent_orig.as_pointer()
                )
            )

            if is_inst and in_eval_scope(judge_obj):
                if not is_anon_gn_prim and inst_orig is not None:
                    eval_inst_source_objs.setdefault(inst_orig.as_pointer(), inst_orig)
                if parent_orig is not None:
                    eval_inst_source_objs.setdefault(parent_orig.as_pointer(), parent_orig)

            if inst_obj.type not in COUNTABLE_EVAL_TYPES:
                continue

            if not getattr(inst, "show_self", True):
                if not is_inst and inst_orig is not None:
                    suppressed_self_ptrs.add(inst_orig.as_pointer())
                continue

            if not in_eval_scope(judge_obj):
                continue

            if is_inst and parent_orig is not None:
                expanded_instancer_ptrs.add(parent_orig.as_pointer())

            row_obj = parent_orig if is_anon_gn_prim else inst_orig
            if row_obj is None:
                continue

            try:
                counts = _count_eval_object_cached(
                    inst_obj,
                    None if is_anon_gn_prim else row_obj,
                    is_anon_gn_prim,
                    direct_mesh_cache,
                    converted_obj_cache,
                    mesh_counter,
                )
            except Exception as exc:
                acc = get_acc(row_obj, _BUCKET_ERROR, is_hidden=False, is_unevaluated=False)
                acc.has_error = True
                acc.error_message = f"{type(exc).__name__}: {exc}"
                continue

            if counts is None:
                continue

            acc = get_acc(row_obj, _BUCKET_EVAL, is_hidden=False, is_unevaluated=False)
            acc.is_hidden = False
            if is_anon_gn_prim:
                acc.tris += counts.tris
                acc.verts += counts.verts
                acc.faces += counts.faces
                acc.edges += counts.edges
            elif is_inst:
                acc.distinct_inst_copies += 1
                acc.single_unit_tris = counts.tris
                acc.tris += counts.tris
                acc.verts += counts.verts
                acc.faces += counts.faces
                acc.edges += counts.edges
                if parent_orig is not None and not acc.fallback_selectable:
                    sel_obj, _ = check_object_instance_selectable(
                        parent_orig,
                        scene,
                        view_layer,
                        view_layer_ptrs=vl_ptrs,
                    )
                    parent_ident = make_object_identity(parent_orig)
                    if sel_obj is not None:
                        acc.fallback_ident = parent_ident
                        acc.fallback_selectable = True
                    elif acc.fallback_ident is None:
                        acc.fallback_ident = parent_ident
            else:
                acc.direct_seen = True
                eval_direct_seen_ptrs.add(row_obj.as_pointer())
                acc.single_unit_tris = counts.tris
                acc.tris += counts.tris
                acc.verts += counts.verts
                acc.faces += counts.faces
                acc.edges += counts.edges

        # In SCENE and COLLECTION scopes, include hidden objects and hidden instancers (4.2).
        if scope in {SCOPE_SCENE, SCOPE_COLLECTION}:
            if scope == SCOPE_SCENE:
                scope_objects = list(iter_objects(scene.objects)) if scene is not None else []
            elif target_collection is not None:
                scope_objects = []
                seen_scope_ptrs: set[int] = set()
                for o in iter_objects(target_collection.all_objects):
                    optr = o.as_pointer()
                    if optr not in seen_scope_ptrs:
                        seen_scope_ptrs.add(optr)
                        scope_objects.append(o)
            else:
                scope_objects = []

            known_objects = (
                list(iter_objects(scene.objects))
                if scene is not None
                else scope_objects
            )
            dupli_children_map: dict[int, list] = {}
            for o in known_objects:
                p = o.parent
                if p is not None and getattr(p, "instance_type", "NONE") in {"VERTS", "FACES"}:
                    dupli_children_map.setdefault(p.as_pointer(), []).append(o)

            instanced_asset_ptrs = _collect_instanced_asset_ptrs(
                scope_objects,
                placed_instance_objs=tuple(eval_inst_source_objs.values()),
                view_layer=view_layer,
                vl_ptrs=vl_ptrs,
                depsgraph=depsgraph,
            )

            def _expand_unexpanded_collection_instance(
                coll,
                *,
                parent_unexpanded: bool,
                multiplier: int,
                root_instancer,
                visited_colls: frozenset[int],
            ) -> None:
                members, active_in_coll = _partition_collection_members(coll)
                coll_member_ptrs = {m.as_pointer() for m in members}
                local_dupli_children: dict[int, list] = {}
                for m in members:
                    p = m.parent
                    if (
                        p is not None
                        and p.as_pointer() in coll_member_ptrs
                        and getattr(p, "instance_type", "NONE") in {"VERTS", "FACES"}
                    ):
                        local_dupli_children.setdefault(p.as_pointer(), []).append(m)

                root_ident = make_object_identity(root_instancer)
                root_sel_obj, _ = check_object_instance_selectable(
                    root_instancer,
                    scene,
                    view_layer,
                    view_layer_ptrs=vl_ptrs,
                )
                root_selectable = root_sel_obj is not None

                for m in members:
                    m_ptr = m.as_pointer()
                    member_unexpanded = parent_unexpanded or (m_ptr not in active_in_coll)

                    if (
                        getattr(m, "instance_type", "NONE") == "COLLECTION"
                        and m.instance_collection is not None
                    ):
                        sub_coll = m.instance_collection
                        sub_ptr = sub_coll.as_pointer()
                        if sub_ptr not in visited_colls:
                            _expand_unexpanded_collection_instance(
                                sub_coll,
                                parent_unexpanded=member_unexpanded,
                                multiplier=multiplier,
                                root_instancer=root_instancer,
                                visited_colls=visited_colls | {sub_ptr},
                            )
                        if not member_unexpanded or not _should_show_object_self(m, depsgraph):
                            continue

                    if not member_unexpanded:
                        continue

                    is_vf = (
                        getattr(m, "instance_type", "NONE") in {"VERTS", "FACES"}
                        and bool(local_dupli_children.get(m_ptr) or dupli_children_map.get(m_ptr))
                    )
                    if is_vf or _has_active_geonodes(m) or _has_active_particle_instancer(m):
                        err_acc = get_acc(m, _BUCKET_ERROR, is_hidden=True, is_unevaluated=False)
                        err_acc.has_error = True
                        err_acc.error_message = "Instanced object cannot be evaluated while hidden"
                        continue

                    if not _should_show_object_self(m, depsgraph):
                        continue

                    if m.type in EVAL_CONVERTIBLE_TYPES:
                        err_acc = get_acc(m, _BUCKET_ERROR, is_hidden=True, is_unevaluated=False)
                        err_acc.has_error = True
                        err_acc.error_message = f"Hidden instanced {m.type} has no base mesh"
                        continue

                    if m.type != "MESH":
                        continue

                    try:
                        counts = _count_base_mesh_cached(m, direct_mesh_cache, mesh_counter)
                    except Exception as exc:
                        err_acc = get_acc(m, _BUCKET_ERROR, is_hidden=True, is_unevaluated=False)
                        err_acc.has_error = True
                        err_acc.error_message = f"{type(exc).__name__}: {exc}"
                        continue

                    acc = get_acc(m, _BUCKET_UNEVAL, is_hidden=True, is_unevaluated=True)
                    acc.distinct_inst_copies += multiplier
                    acc.single_unit_tris = counts.tris
                    acc.tris += counts.tris * multiplier
                    acc.verts += counts.verts * multiplier
                    acc.faces += counts.faces * multiplier
                    acc.edges += counts.edges * multiplier
                    if not acc.fallback_selectable:
                        if root_selectable:
                            acc.fallback_ident = root_ident
                            acc.fallback_selectable = True
                        elif acc.fallback_ident is None:
                            acc.fallback_ident = root_ident

            for obj in scope_objects:
                ptr = obj.as_pointer()
                # Excluded objects actually placed as instances (Collection, Particles,
                # Geometry Nodes, Vertex/Face) are counted through their instancers rather
                # than double-counted as standalone unevaluated items.
                if ptr not in vl_ptrs and ptr in instanced_asset_ptrs:
                    continue

                hidden = not is_visible_in_view_layer(obj, view_layer, view_layer_ptrs=vl_ptrs)

                if (
                    getattr(obj, "instance_type", "NONE") == "COLLECTION"
                    and obj.instance_collection is not None
                ):
                    _expand_unexpanded_collection_instance(
                        obj.instance_collection,
                        parent_unexpanded=hidden,
                        multiplier=1,
                        root_instancer=obj,
                        visited_colls=frozenset({obj.instance_collection.as_pointer()}),
                    )

                if hidden and ptr not in expanded_instancer_ptrs:
                    is_vf_inst = (
                        getattr(obj, "instance_type", "NONE") in {"VERTS", "FACES"}
                        and bool(dupli_children_map.get(ptr))
                    )
                    is_gn_inst = False
                    if _has_active_geonodes(obj):
                        if depsgraph is None or ptr not in vl_ptrs:
                            is_gn_inst = True
                        else:
                            gn_eval = obj.evaluated_get(depsgraph)
                            if gn_eval is None or not getattr(gn_eval, "is_evaluated", False):
                                is_gn_inst = True
                            else:
                                is_gn_inst = _geonodes_has_evaluated_instances(gn_eval)
                    if is_vf_inst or is_gn_inst or _has_active_particle_instancer(obj):
                        err_acc = get_acc(obj, _BUCKET_ERROR, is_hidden=True, is_unevaluated=False)
                        err_acc.direct_seen = True
                        err_acc.has_error = True
                        err_acc.error_message = "Hidden instancer cannot be evaluated"
                        continue

                if (
                    not hidden
                    and getattr(obj, "instance_type", "NONE") in {"VERTS", "FACES"}
                    and ptr not in expanded_instancer_ptrs
                ):
                    children = dupli_children_map.get(ptr, ())
                    countable_children = [
                        c
                        for c in children
                        if c.type in COUNTABLE_EVAL_TYPES
                        or getattr(c, "instance_type", "NONE") != "NONE"
                    ]
                    if countable_children and any(
                        not is_visible_in_view_layer(c, view_layer, view_layer_ptrs=vl_ptrs)
                        for c in countable_children
                    ):
                        err_acc = get_acc(obj, _BUCKET_ERROR, is_hidden=False, is_unevaluated=False)
                        err_acc.direct_seen = True
                        err_acc.has_error = True
                        err_acc.error_message = "Hidden child of instancer cannot be evaluated"
                        continue

                if ptr in eval_direct_seen_ptrs or (ptr, _BUCKET_ERROR) in accumulators:
                    continue
                if not hidden and ptr in expanded_instancer_ptrs:
                    continue
                if ptr in suppressed_self_ptrs or not _should_show_object_self(obj, depsgraph):
                    continue
                if obj.type not in COUNTABLE_EVAL_TYPES:
                    continue

                try:
                    obj_eval = obj.evaluated_get(depsgraph) if ptr in vl_ptrs else obj
                    was_evaluated = bool(
                        ptr in vl_ptrs and getattr(obj_eval, "is_evaluated", False)
                    )
                    if was_evaluated:
                        if _has_active_geonodes(obj):
                            eval_geom_fn = getattr(obj_eval, "evaluated_geometry", None)
                            geom_set = eval_geom_fn() if eval_geom_fn is not None else None
                            gn_mesh = (
                                getattr(geom_set, "mesh", None)
                                if geom_set is not None
                                else None
                            )
                            if (
                                gn_mesh is not None
                                and isinstance(gn_mesh, bpy.types.Mesh)
                                and not is_mesh_in_editmode(obj)
                            ):
                                mkey = gn_mesh.as_pointer()
                                cached = direct_mesh_cache.get(mkey)
                                if cached is not None:
                                    counts = cached[1]
                                else:
                                    counts = (
                                        mesh_counter(obj, gn_mesh, True)
                                        if mesh_counter is not None
                                        else count_mesh_datablock(gn_mesh)
                                    )
                                    direct_mesh_cache[mkey] = (gn_mesh, counts)
                            else:
                                temp_mesh = obj_eval.to_mesh()
                                try:
                                    if temp_mesh is None:
                                        counts = MeshCounts(tris=0, verts=0, faces=0, edges=0)
                                    else:
                                        counts = (
                                            mesh_counter(obj, temp_mesh, True)
                                            if mesh_counter is not None
                                            else count_mesh_datablock(temp_mesh)
                                        )
                                finally:
                                    obj_eval.to_mesh_clear()
                        else:
                            counts = _count_eval_object_cached(
                                obj_eval,
                                obj,
                                False,
                                direct_mesh_cache,
                                converted_obj_cache,
                                mesh_counter,
                            )
                        if counts is None:
                            continue
                        acc = get_acc(obj, _BUCKET_EVAL, is_hidden=hidden, is_unevaluated=False)
                        if acc.distinct_inst_copies > 0:
                            acc.is_hidden = False
                        acc.direct_seen = True
                        acc.single_unit_tris = counts.tris
                        acc.tris += counts.tris
                        acc.verts += counts.verts
                        acc.faces += counts.faces
                        acc.edges += counts.edges
                        eval_direct_seen_ptrs.add(ptr)
                    else:
                        if obj.type != "MESH":
                            continue
                        counts = _count_base_mesh_cached(obj, direct_mesh_cache, mesh_counter)
                        acc = get_acc(obj, _BUCKET_UNEVAL, is_hidden=True, is_unevaluated=True)
                        acc.direct_seen = True
                        acc.single_unit_tris = counts.tris
                        acc.tris += counts.tris
                        acc.verts += counts.verts
                        acc.faces += counts.faces
                        acc.edges += counts.edges
                except Exception as exc:
                    acc = get_acc(obj, _BUCKET_ERROR, is_hidden=hidden, is_unevaluated=False)
                    acc.has_error = True
                    acc.error_message = f"{type(exc).__name__}: {exc}"

    # Build RowRecords and compute totals.
    object_count = 0
    total_tris = 0
    total_verts = 0
    total_faces = 0
    total_edges = 0
    unevaluated_count = 0
    unevaluated_tris = 0
    error_count = 0

    raw_rows: list[RowRecord] = []
    collection_labels = build_collection_labels() if order_keys else {}
    for key in order_keys:
        acc = accumulators[key]
        obj = acc.obj
        copies = (1 if acc.direct_seen else 0) + acc.distinct_inst_copies
        if copies <= 0:
            copies = 1
        has_instances = acc.distinct_inst_copies > 0
        if has_instances and acc.single_unit_tris is not None:
            unit_tris = acc.single_unit_tris
        else:
            unit_tris = acc.tris

        ident = make_object_identity(obj)
        fb_ident = acc.fallback_ident if acc.fallback_ident is not None else ObjectIdentity(name="")
        name_full = ident.name_full or ident.name
        display_name = f"{name_full} \u00d7{copies}" if copies > 1 else name_full
        budget_tris = get_object_budget(obj)

        if acc.has_error:
            error_count += 1
            budget_pct = 0.0
            row_status = STATUS_COUNT_ERROR
        elif acc.is_unevaluated:
            unevaluated_count += 1
            unevaluated_tris += acc.tris
            budget_pct = (unit_tris / budget_tris) * 100.0 if budget_tris > 0 else 0.0
            if budget_tris > 0:
                judged = judge_budget(unit_tris, budget_tris, warning_threshold)
                row_status = STATUS_UNEVALUATED if judged == STATUS_OK else judged
            else:
                row_status = STATUS_UNEVALUATED
        else:
            object_count += 1
            total_tris += acc.tris
            total_verts += acc.verts
            total_faces += acc.faces
            total_edges += acc.edges
            budget_pct = (unit_tris / budget_tris) * 100.0 if budget_tris > 0 else 0.0
            row_status = judge_budget(unit_tris, budget_tris, warning_threshold)

        raw_rows.append(
            RowRecord(
                object_name=ident.name,
                object_name_full=name_full,
                library_path=ident.library_path,
                is_linked=ident.is_linked,
                object_session_uid=ident.session_uid,
                display_name=display_name,
                fallback_object_name=fb_ident.name,
                fallback_object_name_full=fb_ident.name_full,
                fallback_library_path=fb_ident.library_path,
                fallback_is_linked=fb_ident.is_linked,
                fallback_session_uid=fb_ident.session_uid,
                object_type=obj.type,
                collections_label=collection_labels.get(obj.as_pointer(), ""),
                instance_count=copies,
                has_instances=has_instances,
                tris=0 if acc.has_error else acc.tris,
                unit_tris=0 if acc.has_error else unit_tris,
                verts=0 if acc.has_error else acc.verts,
                faces=0 if acc.has_error else acc.faces,
                edges=0 if acc.has_error else acc.edges,
                share_pct=0.0,
                budget_tris=budget_tris,
                budget_pct=budget_pct,
                budget_status=row_status,
                is_hidden=acc.is_hidden,
                is_unevaluated=acc.is_unevaluated,
                has_error=acc.has_error,
                error_message=acc.error_message,
            )
        )

    if total_tris > 0:
        for row in raw_rows:
            if not row.has_error and not row.is_unevaluated:
                row.share_pct = (row.tris / total_tris) * 100.0

    # Sort rows (4.1 & 4.6).
    def _name_tiebreak(r: RowRecord):
        return (
            r.object_name.lower(),
            r.object_name,
            r.object_name_full.lower(),
            r.object_name_full,
            r.library_path,
            r.is_unevaluated,
            r.has_error,
        )

    if sort_by == SORT_VERTS:
        raw_rows.sort(key=lambda r: (-r.verts, *_name_tiebreak(r)))
    elif sort_by == SORT_FACES:
        raw_rows.sort(key=lambda r: (-r.faces, *_name_tiebreak(r)))
    elif sort_by == SORT_NAME:
        raw_rows.sort(key=_name_tiebreak)
    else:
        raw_rows.sort(key=lambda r: (-r.tris, *_name_tiebreak(r)))

    # Filter rows (4.1).
    query = filter_name.strip().lower()
    filtered_rows = [
        r for r in raw_rows
        if (not query or query in r.object_name.lower() or query in r.display_name.lower())
        and (not filter_budget_only or r.budget_status in {STATUS_WARNING, STATUS_OVER})
    ]

    # Scene budget judgment (4.4 & 8 A15: never report OK when unevaluated/errors exist).
    incomplete = (unevaluated_count > 0) or (error_count > 0)
    tris_status = judge_budget(total_tris, max_tris, warning_threshold)
    if incomplete and tris_status == STATUS_OK:
        tris_status = STATUS_INCOMPLETE

    verts_status = judge_budget(total_verts, max_verts, warning_threshold)
    if incomplete and verts_status == STATUS_OK:
        verts_status = STATUS_INCOMPLETE

    if STATUS_OVER in (tris_status, verts_status):
        overall_status = STATUS_OVER
    elif STATUS_WARNING in (tris_status, verts_status):
        overall_status = STATUS_WARNING
    elif incomplete:
        overall_status = STATUS_INCOMPLETE
    elif STATUS_OK in (tris_status, verts_status):
        overall_status = STATUS_OK
    else:
        overall_status = STATUS_NONE

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return SceneCountResult(
        all_rows=raw_rows,
        rows=filtered_rows,
        object_count=object_count,
        total_tris=total_tris,
        total_verts=total_verts,
        total_faces=total_faces,
        total_edges=total_edges,
        unevaluated_count=unevaluated_count,
        unevaluated_tris=unevaluated_tris,
        error_count=error_count,
        tris_budget_status=tris_status,
        verts_budget_status=verts_status,
        overall_status=overall_status,
        elapsed_ms=elapsed_ms,
    )
