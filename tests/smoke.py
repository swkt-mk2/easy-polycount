"""Headless acceptance tests (A1-A11, A13-A16) for Easy Polycount 0.1.0.

Run via: bash tests/run_tests.sh
EPC_TEST_OUTPUT must point to an empty scratch folder.
"""

import ast
import csv
import hashlib
import math
import os
import pathlib
import struct
import time
import types

import bmesh
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
MODULE = "bl_ext.user_default.easy_polycount"
assert bpy.ops.preferences.addon_enable(module=MODULE) == {"FINISHED"}, MODULE

OUT = pathlib.Path(os.environ["EPC_TEST_OUTPUT"])
OUT.mkdir(parents=True, exist_ok=True)
assert not any(OUT.iterdir()), "EPC_TEST_OUTPUT must be empty"

epc = __import__(
    MODULE,
    fromlist=["counting", "handlers", "ops", "props", "translations", "ui"],
)

passed = []


def case(name: str) -> None:
    passed.append(name)
    print("PASS", name, flush=True)


def reset() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if MODULE not in bpy.context.preferences.addons:
        assert bpy.ops.preferences.addon_enable(module=MODULE) == {"FINISHED"}
    bpy.context.preferences.view.language = "en_US"


def state():
    return bpy.context.window_manager.epc_state


def settings():
    return bpy.context.scene.epc_settings


def rows_by_name() -> dict:
    return {r.object_name: r for r in state().rows}


def snapshot() -> dict:
    st = state()
    return {
        "object_count": st.object_count,
        "total_tris": st.total_tris,
        "total_verts": st.total_verts,
        "total_faces": st.total_faces,
        "total_edges": st.total_edges,
        "unevaluated_count": st.unevaluated_count,
        "unevaluated_tris": st.unevaluated_tris,
        "overall_status": st.overall_status,
        "rows": [
            (
                r.object_name,
                r.display_name,
                r.tris,
                r.unit_tris,
                r.verts,
                r.faces,
                r.edges,
                round(r.share_pct, 4),
                r.budget_status,
                r.is_hidden,
                r.is_unevaluated,
            )
            for r in st.rows
        ],
    }


def select(*objs) -> None:
    vl = bpy.context.view_layer
    for o in list(vl.objects):
        if o is not None and o.select_get(view_layer=vl):
            o.select_set(False, view_layer=vl)
    for o in objs:
        if o is not None:
            o.select_set(True, view_layer=vl)
    if objs and objs[-1] is not None:
        vl.objects.active = objs[-1]


def cube(name: str = "Cube", **kw):
    bpy.ops.mesh.primitive_cube_add(**kw)
    obj = bpy.context.object
    obj.name = name
    obj.data.name = name
    return obj


def mesh_obj(name: str, verts, faces, edges=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, edges or [], faces)
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    return obj


def make_n_tris_mesh(name: str, n_tris: int):
    verts = []
    faces = []
    for i in range(n_tris):
        base = i * 3
        verts.extend([(float(i), 0.0, 0.0), (float(i) + 0.5, 1.0, 0.0), (float(i) + 1.0, 0.0, 0.0)])
        faces.append((base, base + 1, base + 2))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    return me


def mesh_with_n_tris(name: str, n_tris: int):
    me = make_n_tris_mesh(name, n_tris)
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    return obj


def mesh_digest(obj) -> str:
    """Deterministic SHA-256 over raw mesh geometry, loops, polygons, and UVs."""
    me = obj.data
    h = hashlib.sha256()
    h.update(struct.pack("<IIII", len(me.vertices), len(me.edges), len(me.loops), len(me.polygons)))

    if len(me.vertices):
        co = [0.0] * (len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        h.update(struct.pack(f"<{len(co)}f", *co))

    if len(me.edges):
        ev = [0] * (len(me.edges) * 2)
        me.edges.foreach_get("vertices", ev)
        h.update(struct.pack(f"<{len(ev)}I", *ev))

    if len(me.loops):
        lv = [0] * len(me.loops)
        me.loops.foreach_get("vertex_index", lv)
        h.update(struct.pack(f"<{len(lv)}I", *lv))

    if len(me.polygons):
        ls = [0] * len(me.polygons)
        lt = [0] * len(me.polygons)
        mi = [0] * len(me.polygons)
        me.polygons.foreach_get("loop_start", ls)
        me.polygons.foreach_get("loop_total", lt)
        me.polygons.foreach_get("material_index", mi)
        h.update(struct.pack(f"<{len(ls)}I", *ls))
        h.update(struct.pack(f"<{len(lt)}I", *lt))
        h.update(struct.pack(f"<{len(mi)}I", *mi))

    for layer in me.uv_layers:
        h.update(layer.name.encode("utf-8"))
        if len(layer.uv):
            uv = [0.0] * (len(layer.uv) * 2)
            layer.uv.foreach_get("vector", uv)
            h.update(struct.pack(f"<{len(uv)}f", *uv))

    return h.hexdigest()


# 0. UI icons, property translation_context, & ja_JP translations sanity check
for icon_name in list(epc.ui.TYPE_ICONS.values()) + list(epc.ui.STATUS_ICONS.values()):
    assert icon_name in epc.ui._VALID_ICONS, f"Invalid Blender 5.2 icon: {icon_name}"

ctxt = epc.translations.TRANSLATION_CONTEXT
assert ctxt == "EasyPolycount"
for prop_id in (
    "scope",
    "target_collection",
    "basis",
    "sort_by",
    "filter_name",
    "filter_budget_only",
    "show_edges",
    "max_tris",
    "max_verts",
    "warning_threshold",
    "auto_update",
    "update_interval",
):
    assert (
        epc.props.EPC_SceneSettings.bl_rna.properties[prop_id].translation_context == ctxt
    ), prop_id
assert epc.props.EPC_ObjectProps.bl_rna.properties["max_tris"].translation_context == ctxt

bpy.context.preferences.view.language = "ja_JP"
bpy.context.preferences.view.use_translate_interface = True
for en_msg, expected_ja in (
    ("Triangles", "三角形"),
    ("Over", "超過"),
    ("Visible", "表示中"),
    ("Type", "種類"),
    ("Basis", "基準"),
    ("Evaluated", "適用後"),
    ("Base", "元"),
    ("Cannot count", "数えられません"),
    ("Outdated", "古い一覧"),
):
    actual_ja = bpy.app.translations.pgettext_iface(en_msg, ctxt)
    assert actual_ja == expected_ja, f"{en_msg!r} -> {actual_ja!r} (expected {expected_ja!r})"
    assert epc.translations.iface(en_msg) == expected_ja
bpy.context.preferences.view.language = "en_US"
assert bpy.app.translations.pgettext_iface("Triangles", ctxt) == "Triangles"
assert epc.translations.iface("Over") == "Over"
case("UI icons exist in Blender 5.2 and dedicated-context ja_JP translations resolve")


# A1. Single default cube
reset()
c1 = cube("Cube")
assert bpy.ops.epc.refresh() == {"FINISHED"}
st = state()
assert st.object_count == 1
assert (st.total_tris, st.total_verts, st.total_faces, st.total_edges) == (12, 8, 6, 12), snapshot()
r = st.rows[0]
assert (r.tris, r.verts, r.faces, r.edges) == (12, 8, 6, 12)
assert abs(r.share_pct - 100.0) < 1e-4
case("A1: single cube reports 12 tris, 8 verts, 6 faces, 12 edges")


# A2. Single octagon N-gon face -> 6 triangles
reset()
oct_verts = [
    (math.cos(2.0 * math.pi * i / 8.0), math.sin(2.0 * math.pi * i / 8.0), 0.0)
    for i in range(8)
]
ngon = mesh_obj("Octagon", oct_verts, [tuple(range(8))])
assert bpy.ops.epc.refresh() == {"FINISHED"}
r = rows_by_name()["Octagon"]
assert (r.tris, r.verts, r.faces, r.edges) == (6, 8, 1, 8), snapshot()
case("A2: 8-gon single face reports 6 triangles")


# A3. Subdivision modifier cube + multiple unshared objects (Evaluated vs Original, sort & filter)
reset()
sub = cube("SubCube")
sub.modifiers.new("Subd", "SUBSURF").levels = 2
box_b = cube("BoxB", location=(3, 0, 0))
oct2 = mesh_obj("OctPlate", oct_verts, [tuple(range(8))])

dg = bpy.context.evaluated_depsgraph_get()
sub_eval = sub.evaluated_get(dg)
tmp_m = sub_eval.to_mesh()
try:
    tmp_m.calc_loop_triangles()
    expected_sub_tris = len(tmp_m.loop_triangles)
finally:
    sub_eval.to_mesh_clear()
assert expected_sub_tris == 192, expected_sub_tris

s = settings()
s.basis = "EVALUATED"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == expected_sub_tris + 12 + 6 == 210
assert [r.object_name for r in state().rows] == ["SubCube", "BoxB", "OctPlate"]

# Sort modes & name filter keep scope total intact
s.sort_by = "NAME"
assert [r.object_name for r in state().rows] == ["BoxB", "OctPlate", "SubCube"]
s.filter_name = "box"
assert [r.object_name for r in state().rows] == ["BoxB"]
assert state().total_tris == 210
assert abs(state().rows[0].share_pct - (12.0 / 210.0 * 100.0)) < 1e-3
s.filter_name = ""
s.sort_by = "TRIS"

# Original basis ignores modifiers without removing them
s.basis = "ORIGINAL"
assert rows_by_name()["SubCube"].tris == 12
assert state().total_tris == 12 + 12 + 6 == 30
assert len(sub.modifiers) == 1
case("A3: subdivision modifier evaluated vs original basis, sorting, and name filter")


# A4. Link duplicates sharing the same mesh -> 2 separate rows, 2x total
reset()
sh_a = cube("SharedA")
sh_b = bpy.data.objects.new("SharedB", sh_a.data)
bpy.context.collection.objects.link(sh_b)
for basis_mode in ("EVALUATED", "ORIGINAL"):
    settings().basis = basis_mode
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert len(state().rows) == 2
    assert {r.object_name for r in state().rows} == {"SharedA", "SharedB"}
    assert state().total_tris == 24 and state().total_verts == 16 and state().total_faces == 12
case("A4: link duplicates sharing a mesh appear as 2 rows with doubled total")


# A5. Hidden & excluded objects across scopes + row selection refusal on hidden/unselectable
reset()
vis = cube("VisCube")
eye_hid = cube("EyeHidden")
eye_hid.modifiers.new("Subd", "SUBSURF").levels = 1  # 48 tris when evaluated
eye_hid.hide_set(True)

vp_hid = cube("ViewportHidden")
vp_hid.modifiers.new("Subd", "SUBSURF").levels = 1
vp_hid.hide_viewport = True

excl_coll = bpy.data.collections.new("ExcludedColl")
bpy.context.scene.collection.children.link(excl_coll)
excl_obj = bpy.data.objects.new("ExcludedCube", vis.data.copy())
excl_coll.objects.link(excl_obj)
bpy.context.view_layer.layer_collection.children["ExcludedColl"].exclude = True

sub_coll = bpy.data.collections.new("Props")
child_coll = bpy.data.collections.new("PropsChild")
bpy.context.scene.collection.children.link(sub_coll)
sub_coll.children.link(child_coll)
prop_obj = cube("ChildProp")
for uc in list(prop_obj.users_collection):
    uc.objects.unlink(prop_obj)
child_coll.objects.link(prop_obj)

s = settings()
s.scope = "VISIBLE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert {r.object_name for r in state().rows} == {"VisCube", "ChildProp"}
assert state().total_tris == 24 and state().unevaluated_count == 0

s.scope = "SELECTED"
select(vis)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert [r.object_name for r in state().rows] == ["VisCube"]

s.scope = "COLLECTION"
s.target_collection = sub_coll
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert [r.object_name for r in state().rows] == ["ChildProp"]

s.scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rmap = rows_by_name()
assert set(rmap) == {"VisCube", "ChildProp", "EyeHidden", "ViewportHidden", "ExcludedCube"}
assert not rmap["VisCube"].is_hidden and not rmap["VisCube"].is_unevaluated
assert rmap["EyeHidden"].is_hidden and not rmap["EyeHidden"].is_unevaluated and rmap["EyeHidden"].tris == 48
assert rmap["ViewportHidden"].is_hidden and rmap["ViewportHidden"].is_unevaluated and rmap["ViewportHidden"].tris == 12
assert rmap["ExcludedCube"].is_hidden and rmap["ExcludedCube"].is_unevaluated and rmap["ExcludedCube"].tris == 12
# Unevaluated base-mesh counts are NOT mixed into evaluated total_tris (4.2)
assert state().total_tris == 12 + 12 + 48 == 72
assert state().unevaluated_count == 2 and state().unevaluated_tris == 24
assert state().overall_status == "INCOMPLETE", "must not display OK when unevaluated objects exist"

# Clicking selectable row selects it; clicking hidden or unselectable row refuses without clearing selection
row_names = [r.object_name for r in state().rows]
assert bpy.ops.epc.select_object(index=row_names.index("ChildProp")) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == prop_obj
assert bpy.ops.epc.select_object(index=row_names.index("EyeHidden")) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == prop_obj
assert bpy.ops.epc.select_object(index=row_names.index("ExcludedCube")) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == prop_obj
vis.hide_select = True
assert bpy.ops.epc.select_object(index=row_names.index("VisCube")) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == prop_obj
case("A5: scopes (Visible, Selected, Collection, Scene), hidden dimming, unevaluated separation, selection refusal")


# A6. Non-mesh objects (Camera, Light, Empty) excluded; empty MESH included as 0
reset()
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
lgt = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", type="SUN"))
emp = bpy.data.objects.new("Marker", None)
for o in (cam, lgt, emp):
    bpy.context.collection.objects.link(o)
empty_me = mesh_obj("EmptyMesh", [], [])
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert [r.object_name for r in state().rows] == ["EmptyMesh"]
r = state().rows[0]
assert (r.tris, r.verts, r.faces, r.edges) == (0, 0, 0, 0)
case("A6: camera, light, and empty excluded; empty mesh listed with 0 counts")


# A7 & A15. Budgets, warning threshold changes, exact boundaries, zero-face mesh, and error resilience
reset()
m799 = mesh_with_n_tris("M799", 799)
m800 = mesh_with_n_tris("M800", 800)
m1000 = mesh_with_n_tris("M1000", 1000)
m1001 = mesh_with_n_tris("M1001", 1001)
m_zero_budget = mesh_with_n_tris("MNoBudget", 500)
m_loose = mesh_obj("LooseOnly", [(0, 0, 0), (1, 0, 0), (2, 0, 0)], [], edges=[(0, 1)])

for o in (m799, m800, m1000, m1001):
    o.epc_props.max_tris = 1000
m_zero_budget.epc_props.max_tris = 0

s = settings()
s.warning_threshold = 80
assert bpy.ops.epc.refresh() == {"FINISHED"}
rmap = rows_by_name()
assert rmap["M799"].budget_status == "OK"
assert rmap["M800"].budget_status == "WARNING"
assert rmap["M1000"].budget_status == "WARNING"
assert rmap["M1001"].budget_status == "OVER"
assert rmap["MNoBudget"].budget_status == "NONE"
assert (rmap["LooseOnly"].tris, rmap["LooseOnly"].verts, rmap["LooseOnly"].edges, rmap["LooseOnly"].faces) == (0, 3, 1, 0)

# Threshold adjustment
s.warning_threshold = 90
assert rows_by_name()["M800"].budget_status == "OK"
assert rows_by_name()["M1000"].budget_status == "WARNING"
assert rows_by_name()["M1001"].budget_status == "OVER"

# Over / Warning Only filter
s.filter_budget_only = True
assert {r.object_name for r in state().rows} == {"M1000", "M1001"}
s.filter_budget_only = False

# Scene budget boundaries (799, 800, 1000, 1001, and 0 disabled)
s.scope = "SELECTED"
s.warning_threshold = 80
s.max_tris = 1000
for target_obj, expected_status in (
    (m799, "OK"),
    (m800, "WARNING"),
    (m1000, "WARNING"),
    (m1001, "OVER"),
):
    select(target_obj)
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert state().overall_status == expected_status, (target_obj.name, state().overall_status)

s.max_tris = 0
s.max_verts = 0
assert state().overall_status == "NONE"

# Total = 0 division safety
select(m_loose)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 0 and state().rows[0].share_pct == 0.0

# Error resilience: one broken mesh counter does not stop the rest, and overall status is not OK
s.scope = "VISIBLE"
s.max_tris = 100_000


def flaky_counter(obj, mesh, _is_eval):
    if obj is not None and obj.name == "M800":
        raise ValueError("synthetic failure")
    return epc.counting.count_mesh_datablock(mesh)


epc.props.sync_wm_state(mesh_counter=flaky_counter)
rmap = rows_by_name()
assert rmap["M800"].has_error and rmap["M800"].budget_status == "COUNT_ERROR"
assert rmap["M799"].tris == 799 and not rmap["M799"].has_error
assert state().error_count == 1
assert state().overall_status == "INCOMPLETE", "count error must prevent OK status"
case("A7 & A15: exact budget boundaries, threshold changes, zero division safety, loose verts, error resilience")


# A8. Save and reopen .blend preserves scene settings and per-object budgets; refresh does not dirty .blend
reset()
p_cube = cube("PersistCube")
p_cube.epc_props.max_tris = 345
s = settings()
s.scope = "SCENE"
s.basis = "ORIGINAL"
s.sort_by = "NAME"
s.show_edges = True
s.max_tris = 4321
s.max_verts = 8765
s.warning_threshold = 72
s.auto_update = False

blend_file = OUT / "persist_test.blend"
assert bpy.ops.wm.save_as_mainfile(filepath=str(blend_file)) == {"FINISHED"}

reset()
assert settings().max_tris == 10_000
assert bpy.ops.wm.open_mainfile(filepath=str(blend_file)) == {"FINISHED"}
s = settings()
assert (s.scope, s.basis, s.sort_by, s.show_edges) == ("SCENE", "ORIGINAL", "NAME", True)
assert (s.max_tris, s.max_verts, s.warning_threshold, s.auto_update) == (4321, 8765, 72, False)
assert bpy.context.scene.objects["PersistCube"].epc_props.max_tris == 345
assert not bpy.data.is_dirty
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert not bpy.data.is_dirty, "refreshing WindowManager SKIP_SAVE rows must not dirty the .blend file"
case("A8: settings and object budgets persist across save/open; recounting keeps .blend clean")


# A9 & A11. UTF-8 BOM CSV export with Japanese names + non-destructive mesh data hash verification
reset()
jp_coll = bpy.data.collections.new("キャラ部品")
bpy.context.scene.collection.children.link(jp_coll)
hair = cube("髪の毛")
sword = mesh_obj("剣_メイン", oct_verts, [tuple(range(8))])
for o in (hair, sword):
    for uc in list(o.users_collection):
        uc.objects.unlink(o)
    jp_coll.objects.link(o)
hair.modifiers.new("Subd", "SUBSURF").levels = 1  # 48 tris evaluated
hair.epc_props.max_tris = 40  # OVER (48 > 40)

hash_hair_before = mesh_digest(hair)
hash_sword_before = mesh_digest(sword)

bpy.context.preferences.view.language = "ja_JP"
bpy.context.preferences.view.use_translate_interface = True
assert bpy.ops.epc.refresh() == {"FINISHED"}
csv_path = OUT / "polycount_ja.csv"
assert bpy.ops.epc.export_csv(filepath=str(csv_path)) == {"FINISHED"}
bpy.context.preferences.view.language = "en_US"

# Verify mesh hashes untouched across refresh & CSV export (A11)
assert mesh_digest(hair) == hash_hair_before
assert mesh_digest(sword) == hash_sword_before
settings().basis = "ORIGINAL"
assert bpy.ops.epc.refresh() == {"FINISHED"}
csv_en_path = OUT / "polycount_en.csv"
assert bpy.ops.epc.export_csv(filepath=str(csv_en_path)) == {"FINISHED"}
assert mesh_digest(hair) == hash_hair_before
assert mesh_digest(sword) == hash_sword_before

# Verify UTF-8 BOM and round-trip CSV contents in both ja_JP and en_US UI languages (A9)
raw_bytes = csv_path.read_bytes()
assert raw_bytes.startswith(b"\xef\xbb\xbf"), "CSV must start with UTF-8 BOM for Excel"
with open(csv_path, encoding="utf-8-sig", newline="") as fh:
    csv_rows = list(csv.reader(fh))

assert csv_rows[0] == [
    "名前", "種類", "コレクション", "三角形", "頂点", "面", "辺", "割合", "個別予算", "状態", "基準", "範囲"
], csv_rows[0]
assert len(csv_rows) == 3
assert csv_rows[1] == [
    "髪の毛", "MESH", "キャラ部品", "48", "26", "24", "48", "88.89", "40", "超過", "適用後", "表示中"
], csv_rows[1]
assert (
    csv_rows[2][0] == "剣_メイン"
    and csv_rows[2][3] == "6"
    and csv_rows[2][9] == ""
    and csv_rows[2][10] == "適用後"
    and csv_rows[2][11] == "表示中"
), csv_rows[2]

with open(csv_en_path, encoding="utf-8-sig", newline="") as fh:
    csv_en_rows = list(csv.reader(fh))

assert csv_en_rows[0] == [
    "Name", "Type", "Collection", "Triangles", "Vertices", "Faces", "Edges",
    "Share (%)", "Individual Budget", "Status", "Basis", "Scope",
], csv_en_rows[0]
assert (
    csv_en_rows[1][0] == "髪の毛"
    and csv_en_rows[1][3] == "12"
    and csv_en_rows[1][9] == "OK"
    and csv_en_rows[1][10] == "Original"
    and csv_en_rows[1][11] == "Visible"
), csv_en_rows[1]
case("A9 & A11: UTF-8 BOM CSV round-trips Japanese/English labels and leaves mesh hashes unchanged")


# A13. Instances: Collection instances, hidden/excluded source, GN instances (Realize off/on), nested, make real
reset()
asset_coll = bpy.data.collections.new("AssetColl")
bpy.context.scene.collection.children.link(asset_coll)
src_cube = cube("MasterCube")
for uc in list(src_cube.users_collection):
    uc.objects.unlink(src_cube)
asset_coll.objects.link(src_cube)

empties = []
for idx in range(3):
    inst_e = bpy.data.objects.new(f"InstEmpty_{idx}", None)
    inst_e.instance_type = "COLLECTION"
    inst_e.instance_collection = asset_coll
    inst_e.location = (float(idx + 1) * 3.0, 0.0, 0.0)
    bpy.context.collection.objects.link(inst_e)
    empties.append(inst_e)

# 13a: Visible source (1) + 3 collection instances = 48 tris ("MasterCube ×4")
# Individual budget compares against 1 copy (D1: 12 vs 15 -> WARNING, not OVER), scene budget against 48
src_cube.epc_props.max_tris = 15
settings().max_tris = 40
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48
r = rows_by_name()["MasterCube"]
assert r.instance_count == 4 and r.unit_tris == 12 and r.tris == 48 and "\u00d74" in r.display_name
assert r.budget_status == "WARNING", f"D1 unit budget expected WARNING, got {r.budget_status}"
assert state().overall_status == "OVER"

# Original basis does not expand instances
settings().basis = "ORIGINAL"
assert state().total_tris == 12 and rows_by_name()["MasterCube"].instance_count == 1
settings().basis = "EVALUATED"

# 13b: Source hidden, then source in excluded collection -> 3 instances = 36 tris; row click selects instancer
src_cube.hide_set(True)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 36 and rows_by_name()["MasterCube"].instance_count == 3
src_cube.hide_set(False)

bpy.context.view_layer.layer_collection.children["AssetColl"].exclude = True
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 36 and rows_by_name()["MasterCube"].instance_count == 3
assert bpy.ops.epc.select_object(index=0) == {"FINISHED"}
assert bpy.context.view_layer.objects.active in empties, "fallback must select an instancer when source is excluded"

# Scope SELECTED on 2 instancers -> 24 tris (judged by parent instancer!)
select(empties[0], empties[1])
settings().scope = "SELECTED"
assert state().total_tris == 24 and rows_by_name()["MasterCube"].instance_count == 2
settings().scope = "SCENE"
assert state().total_tris == 36, "excluded asset definition must not double-count in SCENE scope"
settings().scope = "VISIBLE"

# 13c: Nested collection instances (OuterColl -> 2x InnerEmpty -> AssetColl; 2 OuterEmpties -> 2 * 2 * 12 = 48 tris)
for e in empties:
    bpy.data.objects.remove(e, do_unlink=True)
outer_coll = bpy.data.collections.new("OuterColl")
bpy.context.scene.collection.children.link(outer_coll)
for idx in range(2):
    ie = bpy.data.objects.new(f"InnerInst_{idx}", None)
    ie.instance_type = "COLLECTION"
    ie.instance_collection = asset_coll
    outer_coll.objects.link(ie)
bpy.context.view_layer.layer_collection.children["OuterColl"].exclude = True

outer_empties = []
for idx in range(2):
    oe = bpy.data.objects.new(f"OuterInst_{idx}", None)
    oe.instance_type = "COLLECTION"
    oe.instance_collection = outer_coll
    bpy.context.collection.objects.link(oe)
    outer_empties.append(oe)

assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48 and rows_by_name()["MasterCube"].instance_count == 4

# 13d: Make Instances Real does not double-count
select(*outer_empties)
with bpy.context.temp_override(
    active_object=outer_empties[0],
    selected_objects=outer_empties,
    selected_editable_objects=outer_empties,
):
    assert bpy.ops.object.duplicates_make_real() == {"FINISHED"}
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48

# 13e: Geometry Nodes instances (Object Info AND in-tree Mesh Cube primitive, Realize OFF vs ON)
reset()
gn_assets = bpy.data.collections.new("GNAssets")
bpy.context.scene.collection.children.link(gn_assets)
gn_src = cube("GNSourceCube")
for uc in list(gn_src.users_collection):
    uc.objects.unlink(gn_src)
gn_assets.objects.link(gn_src)
bpy.context.view_layer.layer_collection.children["GNAssets"].exclude = True

quad_pts = mesh_obj("ScatterHost", [(0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0)], [(0, 1, 2, 3)])
mod = quad_pts.modifiers.new("Scatter", "NODES")
tree = bpy.data.node_groups.new("ScatterTree", "GeometryNodeTree")
tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
n_in = tree.nodes.new("NodeGroupInput")
n_out = tree.nodes.new("NodeGroupOutput")
n_iop = tree.nodes.new("GeometryNodeInstanceOnPoints")
n_obj = tree.nodes.new("GeometryNodeObjectInfo")
n_obj.inputs["Object"].default_value = gn_src
n_obj.inputs["As Instance"].default_value = True
tree.links.new(n_in.outputs[0], n_iop.inputs["Points"])
tree.links.new(n_obj.outputs["Geometry"], n_iop.inputs["Instance"])
tree.links.new(n_iop.outputs["Instances"], n_out.inputs[0])
mod.node_group = tree

assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48
assert rows_by_name()["GNSourceCube"].instance_count == 4 and rows_by_name()["GNSourceCube"].tris == 48

# Add Realize Instances -> still 48 total tris
n_real = tree.nodes.new("GeometryNodeRealizeInstances")
tree.links.new(n_iop.outputs["Instances"], n_real.inputs["Geometry"])
tree.links.new(n_real.outputs["Geometry"], n_out.inputs[0])
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48 and rows_by_name()["ScatterHost"].tris == 48

# In-tree GN Mesh Cube primitive (no source object) -> merged into ScatterHost whether Realize is OFF or ON
for link in list(tree.links):
    tree.links.remove(link)
n_mcube = tree.nodes.new("GeometryNodeMeshCube")
tree.links.new(n_in.outputs[0], n_iop.inputs["Points"])
tree.links.new(n_mcube.outputs["Mesh"], n_iop.inputs["Instance"])
tree.links.new(n_iop.outputs["Instances"], n_out.inputs[0])
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48
assert rows_by_name()["ScatterHost"].tris == 48 and rows_by_name()["ScatterHost"].instance_count == 1
case("A13: collection instances, hidden/excluded sources, nested instances, make-real, and GN instances")


# A14. Auto-update consistency across edit, undo/redo, delete, scene switch, file reload, auto-pause, and disable
reset()
settings().auto_update = True
a = cube("AutoA")
b = cube("AutoB", location=(3, 0, 0))
bpy.context.view_layer.update()
auto_snap = snapshot()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert auto_snap == snapshot() and auto_snap["total_tris"] == 24

# Mesh edit (subdivide AutoA -> 24 faces = 48 tris)
bm = bmesh.new()
bm.from_mesh(a.data)
bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)
bm.to_mesh(a.data)
bm.free()
a.data.update()
bpy.context.view_layer.update()
auto_after_edit = snapshot()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert auto_after_edit == snapshot() and auto_after_edit["total_tris"] == 48 + 12 == 60

# Undo / Redo pathway
if bpy.ops.ed.undo.poll():
    bpy.ops.ed.undo_push(message="Before extra cube")
    c_undo = cube("UndoCube")
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="After extra cube")
    assert bpy.ops.ed.undo() == {"FINISHED"}
    snap_undo = snapshot()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert snap_undo == snapshot()
    assert bpy.ops.ed.redo() == {"FINISHED"}
    snap_redo = snapshot()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert snap_redo == snapshot()
else:
    # In standard headless `-b`, Blender leaves wm->undo_stack NULL; test undo_post & redo_post handlers directly
    orig_b_mesh = b.data
    alt_b_mesh = make_n_tris_mesh("AltMesh", 5)
    b.data = alt_b_mesh
    for fn in list(bpy.app.handlers.undo_post):
        fn(bpy.context.scene)
    snap_undo = snapshot()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert snap_undo == snapshot() and snap_undo["total_tris"] == 48 + 5 == 53
    b.data = orig_b_mesh
    for fn in list(bpy.app.handlers.redo_post):
        fn(bpy.context.scene)
    snap_redo = snapshot()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert snap_redo == snapshot() and snap_redo["total_tris"] == 60

# Delete object
bpy.data.objects.remove(b, do_unlink=True)
bpy.context.view_layer.update()
auto_after_del = snapshot()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert auto_after_del == snapshot() and auto_after_del["total_tris"] == 48

# Scene switch (in headless `-b`, a Window exists, but the WM event loop does not tick so
# Window.scene msgbus notifications do not fire during synchronous script execution)
orig_scene = bpy.context.scene
scene2 = bpy.data.scenes.new("SecondScene")
sc2_cube = bpy.data.objects.new("Scene2Cube", make_n_tris_mesh("Sc2Mesh", 7))
scene2.collection.objects.link(sc2_cube)
if bpy.context.window is not None:
    bpy.context.window.scene = scene2
    bpy.context.view_layer.update()
    if bpy.app.background:
        epc.handlers._on_window_scene_changed()
    auto_sc2 = snapshot()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert auto_sc2 == snapshot() and auto_sc2["total_tris"] == 7
    bpy.context.window.scene = orig_scene
    if bpy.app.background:
        epc.handlers._on_window_scene_changed()
else:
    with bpy.context.temp_override(scene=scene2, view_layer=scene2.view_layers[0]):
        scene2.view_layers[0].update()
        epc.handlers._on_window_scene_changed()
        auto_sc2 = snapshot()
        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert auto_sc2 == snapshot() and auto_sc2["total_tris"] == 7
    epc.handlers._on_window_scene_changed()
assert state().total_tris == 48 and state().last_scene_name == orig_scene.name

# File reload
reload_file = OUT / "reload_auto.blend"
assert bpy.ops.wm.save_as_mainfile(filepath=str(reload_file)) == {"FINISHED"}
cube("TransientUnsavedCube")
assert bpy.ops.wm.open_mainfile(filepath=str(reload_file)) == {"FINISHED"}
auto_reloaded = snapshot()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert auto_reloaded == snapshot() and auto_reloaded["total_tris"] == 48

# Auto-pause (>100ms threshold) pauses auto-update until resumed
prev_limit = epc.props.AUTO_PAUSE_MS
try:
    epc.props.AUTO_PAUSE_MS = 0.0
    cube("TriggerPauseCube")
    bpy.context.view_layer.update()
    assert state().auto_paused, "exceeding threshold must set auto_paused"
    tris_when_paused = state().total_tris
    cube("IgnoredWhilePaused")
    bpy.context.view_layer.update()
    assert state().total_tris == tris_when_paused, "auto-update must stay paused"
finally:
    epc.props.AUTO_PAUSE_MS = prev_limit
assert bpy.ops.epc.resume_auto() == {"FINISHED"}
assert not state().auto_paused and state().total_tris == tris_when_paused + 12

# Clean unregister leaves zero handlers and zero timers
assert epc.handlers.is_timer_registered(), "debounce timer should be registered before disable"
timer_fn = epc.handlers._timer_tick
assert bpy.ops.preferences.addon_disable(module=MODULE) == {"FINISHED"}
assert not bpy.app.timers.is_registered(timer_fn)
for handler_list in (
    bpy.app.handlers.depsgraph_update_post,
    bpy.app.handlers.undo_post,
    bpy.app.handlers.redo_post,
    bpy.app.handlers.load_post,
):
    assert not any(getattr(fn, "__module__", "").startswith(MODULE) for fn in handler_list)
assert bpy.ops.preferences.addon_enable(module=MODULE) == {"FINISHED"}
case("A14: auto-update matches manual refresh across edit/undo/redo/delete/scene/reload; clean unregister")


# A16. CURVE & FONT basis switch, Edit Mode live BMesh counting, and Linked / Library Override read-only
reset()
cdata = bpy.data.curves.new("BevelCurve", type="CURVE")
cdata.dimensions = "3D"
cdata.bevel_depth = 0.1
spline = cdata.splines.new("POLY")
spline.points.add(2)
spline.points[0].co = (0.0, 0.0, 0.0, 1.0)
spline.points[1].co = (1.0, 0.0, 0.0, 1.0)
spline.points[2].co = (1.0, 1.0, 0.0, 1.0)
curve_obj = bpy.data.objects.new("CurveObj", cdata)
bpy.context.collection.objects.link(curve_obj)

fdata = bpy.data.curves.new("TextData", type="FONT")
fdata.body = "Hi"
fdata.extrude = 0.05
font_obj = bpy.data.objects.new("FontObj", fdata)
bpy.context.collection.objects.link(font_obj)

settings().basis = "EVALUATED"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rmap = rows_by_name()
assert rmap["CurveObj"].object_type == "CURVE" and rmap["CurveObj"].tris > 0
assert rmap["FontObj"].object_type == "FONT" and rmap["FontObj"].tris > 0

settings().basis = "ORIGINAL"
assert len(state().rows) == 0, "CURVE and FONT have no base Mesh in ORIGINAL basis"

# Edit Mode live BMesh counting (both ORIGINAL via bmesh and EVALUATED via R1 to_mesh)
reset()
ed = cube("EditTarget")
select(ed)
assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
bm = bmesh.from_edit_mesh(ed.data)
bmesh.ops.poke(bm, faces=list(bm.faces))  # 6 quads -> 24 triangles, while ed.data still has 6 quads
bmesh.update_edit_mesh(ed.data)
bpy.context.view_layer.update()
assert len(ed.data.polygons) == 6, "base mesh datablock not flushed yet"

settings().basis = "ORIGINAL"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["EditTarget"].tris == 24 and rows_by_name()["EditTarget"].verts == 14

settings().basis = "EVALUATED"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["EditTarget"].tris == 24, "R1: edit-mode mesh without modifiers must use to_mesh()"
ed.modifiers.new("Subd", "SUBSURF").levels = 1  # 24 tris * 3 quads/tri = 72 quads = 144 tris
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["EditTarget"].tris == 144
assert bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}

# Linked library object and Library Override object read-only budget check
reset()
lib_coll = bpy.data.collections.new("LibAssetColl")
bpy.context.scene.collection.children.link(lib_coll)
lib_cube = cube("LibCube")
for uc in list(lib_cube.users_collection):
    uc.objects.unlink(lib_cube)
lib_coll.objects.link(lib_cube)
lib_file = OUT / "library_asset.blend"
assert bpy.ops.wm.save_as_mainfile(filepath=str(lib_file)) == {"FINISHED"}

reset()
with bpy.data.libraries.load(str(lib_file), link=True) as (_data_from, data_to):
    data_to.objects = ["LibCube"]
linked_obj = data_to.objects[0]
bpy.context.collection.objects.link(linked_obj)
assert linked_obj.library is not None
assert not epc.counting.is_budget_editable(linked_obj)

# ID.override_create() (remap_local_usages=False) creates a new local override Object also
# named "LibCube" while leaving linked_obj linked in the scene collection. Linking
# override_obj places both objects in the scene, so depsgraph.object_instances emits both
# visible meshes (12 + 12 = 24 triangles across 2 rows).
override_obj = linked_obj.override_create()
assert override_obj is not None and override_obj.override_library is not None
if not any(
    o is not None and o.as_pointer() == override_obj.as_pointer()
    for o in bpy.context.collection.objects
):
    bpy.context.collection.objects.link(override_obj)
assert not epc.counting.is_budget_editable(override_obj)

bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()
lib_ptrs = {linked_obj.as_pointer(), override_obj.as_pointer()}
drawn_ptrs = {
    inst.object.original.as_pointer()
    for inst in dg.object_instances
    if not inst.is_instance and inst.object.original is not None
}
assert lib_ptrs.issubset(drawn_ptrs), "both linked_obj and override_obj are emitted by depsgraph"

assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().object_count == 2 and len(state().rows) == 2 and state().total_tris == 24
case("A16: CURVE/FONT basis switch, live Edit Mode BMesh/to_mesh, and linked/override read-only")


# Same-name local "Rock" (48 tris) + linked "Rock" (12 tris): 2 rows, 60 tris, identity selection & CSV
reset()
_lib_rock = cube("Rock")  # 12 triangles in external .blend
rock_lib_file = OUT / "rock_library.blend"
assert bpy.ops.wm.save_as_mainfile(filepath=str(rock_lib_file)) == {"FINISHED"}

reset()
local_rock = mesh_with_n_tris("Rock", 48)  # 48 triangles locally
with bpy.data.libraries.load(str(rock_lib_file), link=True) as (_data_from, data_to):
    data_to.objects = ["Rock"]
linked_rock = data_to.objects[0]
bpy.context.collection.objects.link(linked_rock)
bpy.context.view_layer.update()

assert local_rock.name == "Rock" and linked_rock.name == "Rock"
assert local_rock.library is None and linked_rock.library is not None
assert linked_rock.visible_get(view_layer=bpy.context.view_layer)
assert epc.counting.is_visible_in_view_layer(local_rock, bpy.context.view_layer)
assert epc.counting.is_visible_in_view_layer(linked_rock, bpy.context.view_layer)

s = settings()
s.scope = "VISIBLE"
for basis_mode in ("EVALUATED", "ORIGINAL"):
    s.basis = basis_mode
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert state().object_count == 2 and len(state().rows) == 2, snapshot()
    assert state().total_tris == 60, snapshot()
    assert [(r.object_name, r.is_linked, r.tris) for r in state().rows] == [
        ("Rock", False, 48),
        ("Rock", True, 12),
    ], snapshot()
s.basis = "EVALUATED"
assert bpy.ops.epc.refresh() == {"FINISHED"}

# Display name & CSV distinguish linked "Rock" via name_full
assert state().rows[0].display_name == "Rock"
assert state().rows[1].display_name == linked_rock.name_full
assert state().rows[0].display_name != state().rows[1].display_name
same_name_csv = OUT / "same_name_rocks.csv"
assert bpy.ops.epc.export_csv(filepath=str(same_name_csv)) == {"FINISHED"}
with open(same_name_csv, encoding="utf-8-sig", newline="") as fh:
    rock_csv_rows = list(csv.reader(fh))
assert [row[0] for row in rock_csv_rows[1:]] == ["Rock", linked_rock.name_full], rock_csv_rows

# Row selection targets the exact datablock by identity (never confusing local vs linked "Rock")
vl = bpy.context.view_layer
assert bpy.ops.epc.select_object(index=0) == {"FINISHED"}
assert vl.objects.active == local_rock
assert local_rock.select_get(view_layer=vl) and not linked_rock.select_get(view_layer=vl)

assert bpy.ops.epc.select_object(index=1) == {"FINISHED"}
assert vl.objects.active == linked_rock
assert linked_rock.select_get(view_layer=vl) and not local_rock.select_get(view_layer=vl)

assert bpy.ops.epc.select_object(index=0) == {"FINISHED"}
assert vl.objects.active == local_rock

# When linked "Rock" cannot be selected (unselectable collection), refuse with reason instead of picking local "Rock"
locked_coll = bpy.data.collections.new("LockedLinkedColl")
bpy.context.scene.collection.children.link(locked_coll)
bpy.context.collection.objects.unlink(linked_rock)
locked_coll.objects.link(linked_rock)
locked_coll.hide_select = True
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().object_count == 2 and state().total_tris == 60
_, locked_reason = epc.counting.check_object_selectable(
    epc.ops._row_identity(state().rows[1]),
    bpy.context.scene,
    vl,
)
assert locked_reason == "Collection containing '{name}' is marked unselectable", locked_reason
assert bpy.ops.epc.select_object(index=1) == {"CANCELLED"}
assert vl.objects.active == local_rock and local_rock.select_get(view_layer=vl)

# When local "Rock" is deleted while table rows are stale (and same-name linked "Rock" is selectable),
# selecting stale row 0 must refuse with "no longer exists" rather than picking linked "Rock"
locked_coll.hide_select = False
assert bpy.ops.epc.select_object(index=1) == {"FINISHED"}
assert vl.objects.active == linked_rock
s.auto_update = False
bpy.data.objects.remove(local_rock, do_unlink=True)
_, missing_reason = epc.counting.check_object_selectable(
    epc.ops._row_identity(state().rows[0]),
    bpy.context.scene,
    vl,
)
assert missing_reason == "Object '{name}' no longer exists", missing_reason
assert bpy.ops.epc.select_object(index=0) == {"CANCELLED"}
assert vl.objects.active == linked_rock and linked_rock.select_get(view_layer=vl)
case("Linked & local same-name objects ('Rock'): 2 rows / 60 tris, identity selection, and name_full CSV")


# Review Issue 1: Stale list detection across Scene and ViewLayer switches when auto_update is OFF
reset()
sc_a = bpy.context.scene
sc_a.name = "SceneA"
cube("SceneACube")
sc_a.epc_settings.auto_update = False
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    state().total_tris == 12
    and not epc.props.is_state_stale(bpy.context)
    and not epc.props.is_state_stale()
)
assert bpy.ops.epc.export_csv.poll()
assert bpy.ops.epc.select_object.poll()
assert bpy.ops.epc.focus_object.poll()

sc_b = bpy.data.scenes.new("SceneB")
sc_b.epc_settings.auto_update = False
sc_b_obj = bpy.data.objects.new("SceneBMesh", make_n_tris_mesh("ScBMeshData", 5))
sc_b.collection.objects.link(sc_b_obj)

if bpy.context.window is not None:
    bpy.context.window.scene = sc_b
    bpy.context.view_layer.update()
    epc.handlers._on_window_scene_changed()
    assert epc.props.is_state_stale(bpy.context) and epc.props.is_state_stale(), (
        "Scene switch with auto OFF must mark state stale"
    )
    assert not bpy.ops.epc.export_csv.poll(), "export_csv poll must be False when list belongs to another scene"
    assert not bpy.ops.epc.select_object.poll(), "select_object poll must be False when list is stale"
    assert not bpy.ops.epc.focus_object.poll(), "focus_object poll must be False when list is stale"
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert not epc.props.is_state_stale(bpy.context) and not epc.props.is_state_stale()
    assert state().total_tris == 5 and state().last_scene_uid == sc_b.session_uid
    assert bpy.ops.epc.export_csv.poll() and bpy.ops.epc.select_object.poll()

    # Switching ViewLayer within the same scene also marks the list stale until recounted
    vl_b2 = sc_b.view_layers.new(name="ViewLayerB2")
    bpy.context.window.view_layer = vl_b2
    bpy.context.view_layer.update()
    epc.handlers._on_window_scene_changed()
    assert epc.props.is_state_stale(bpy.context) and epc.props.is_state_stale(), (
        "ViewLayer switch must mark state stale"
    )
    assert not bpy.ops.epc.export_csv.poll() and not bpy.ops.epc.select_object.poll()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert not epc.props.is_state_stale(bpy.context) and state().last_view_layer_name == "ViewLayerB2"
    assert bpy.ops.epc.export_csv.poll()
else:
    with bpy.context.temp_override(scene=sc_b, view_layer=sc_b.view_layers[0]):
        epc.handlers._on_window_scene_changed()
        assert epc.props.is_state_stale(bpy.context) and epc.props.is_state_stale()
        assert not bpy.ops.epc.export_csv.poll()
        assert not bpy.ops.epc.select_object.poll()
        assert not bpy.ops.epc.focus_object.poll()
        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert not epc.props.is_state_stale(bpy.context) and state().total_tris == 5
        assert bpy.ops.epc.export_csv.poll()
    vl_b2 = sc_b.view_layers.new(name="ViewLayerB2")
    with bpy.context.temp_override(scene=sc_b, view_layer=vl_b2):
        assert epc.props.is_state_stale(bpy.context) and epc.props.is_state_stale()
        assert not bpy.ops.epc.export_csv.poll()
        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert not epc.props.is_state_stale(bpy.context) and state().last_view_layer_name == "ViewLayerB2"
case("Issue 1: scene/view-layer switch with auto OFF marks list stale and refuses select/focus/export until refreshed")


# Review Issues 3 & 2: Hidden source object in SCENE scope (3) + hidden instancers (2: collection, nested, GN, verts, particles)
reset()
src_coll = bpy.data.collections.new("Src")
bpy.context.scene.collection.children.link(src_coll)
src_cube_3 = cube("SrcCube")
for uc in list(src_cube_3.users_collection):
    uc.objects.unlink(src_cube_3)
src_coll.objects.link(src_cube_3)

src_empties = []
for idx in range(3):
    e_inst = bpy.data.objects.new(f"SrcInst_{idx}", None)
    e_inst.instance_type = "COLLECTION"
    e_inst.instance_collection = src_coll
    bpy.context.collection.objects.link(e_inst)
    src_empties.append(e_inst)

s = settings()
s.scope = "SCENE"
s.basis = "EVALUATED"
s.max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48 and state().overall_status == "OK"

# Issue 3: Hiding SrcCube via eye icon in SCENE scope must still include its 12 tris -> 48 total
src_cube_3.hide_set(True)
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 48, f"Issue 3: expected 48 tris with hidden SrcCube in SCENE scope, got {state().total_tris}"
assert rows_by_name()["SrcCube"].instance_count == 4 and rows_by_name()["SrcCube"].tris == 48
assert state().unevaluated_count == 0 and state().overall_status == "OK"

# Issue 2a: Hiding 1 collection-instancer Empty separates its 12 tris as unevaluated [Base] and prevents OK status
src_cube_3.hide_set(False)
src_empties[0].hide_set(True)
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 36, snapshot()
assert state().unevaluated_count == 1 and state().unevaluated_tris == 12, snapshot()
assert state().overall_status == "INCOMPLETE", f"expected INCOMPLETE, got {state().overall_status}"
eval_rows = [r for r in state().rows if not r.is_unevaluated]
uneval_rows = [r for r in state().rows if r.is_unevaluated]
assert len(eval_rows) == 1 and eval_rows[0].tris == 36 and eval_rows[0].instance_count == 3
assert len(uneval_rows) == 1 and uneval_rows[0].tris == 12 and uneval_rows[0].instance_count == 1 and uneval_rows[0].is_hidden

# Issue 2b: Nested hidden collection instancer expands recursively into [Base] counts
reset()
nest_leaf = bpy.data.collections.new("NestLeaf")
bpy.context.scene.collection.children.link(nest_leaf)
leaf_cube = cube("LeafCube")
for uc in list(leaf_cube.users_collection):
    uc.objects.unlink(leaf_cube)
nest_leaf.objects.link(leaf_cube)
bpy.context.view_layer.layer_collection.children["NestLeaf"].exclude = True

nest_mid = bpy.data.collections.new("NestMid")
bpy.context.scene.collection.children.link(nest_mid)
for idx in range(2):
    mid_e = bpy.data.objects.new(f"MidEmpty_{idx}", None)
    mid_e.instance_type = "COLLECTION"
    mid_e.instance_collection = nest_leaf
    nest_mid.objects.link(mid_e)
bpy.context.view_layer.layer_collection.children["NestMid"].exclude = True

top_hidden_e = bpy.data.objects.new("TopHiddenEmpty", None)
top_hidden_e.instance_type = "COLLECTION"
top_hidden_e.instance_collection = nest_mid
bpy.context.collection.objects.link(top_hidden_e)
top_hidden_e.hide_set(True)

settings().scope = "SCENE"
settings().max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 0
assert state().unevaluated_count == 1 and state().unevaluated_tris == 24, snapshot()
assert state().rows[0].object_name == "LeafCube" and state().rows[0].instance_count == 2 and state().rows[0].is_unevaluated
assert state().overall_status == "INCOMPLETE"

# Issue 2c: Hidden uncountable instancers (Geometry Nodes, Vertex instancer, Particle instancer) -> Cannot count & not OK
reset()
gn_asset_c = bpy.data.collections.new("HiddenGNAsset")
bpy.context.scene.collection.children.link(gn_asset_c)
gn_leaf = cube("HiddenGNLeaf")
for uc in list(gn_leaf.users_collection):
    uc.objects.unlink(gn_leaf)
gn_asset_c.objects.link(gn_leaf)
bpy.context.view_layer.layer_collection.children["HiddenGNAsset"].exclude = True

gn_hidden_host = mesh_obj("HiddenGNHost", [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0, 1, 2, 3)])
gn_mod = gn_hidden_host.modifiers.new("Scatter", "NODES")
gn_tree = bpy.data.node_groups.new("HiddenScatterTree", "GeometryNodeTree")
gn_tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
gn_tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
g_in = gn_tree.nodes.new("NodeGroupInput")
g_out = gn_tree.nodes.new("NodeGroupOutput")
g_iop = gn_tree.nodes.new("GeometryNodeInstanceOnPoints")
g_info = gn_tree.nodes.new("GeometryNodeObjectInfo")
g_info.inputs["Object"].default_value = gn_leaf
g_info.inputs["As Instance"].default_value = True
gn_tree.links.new(g_in.outputs[0], g_iop.inputs["Points"])
gn_tree.links.new(g_info.outputs["Geometry"], g_iop.inputs["Instance"])
gn_tree.links.new(g_iop.outputs["Instances"], g_out.inputs[0])
gn_mod.node_group = gn_tree
gn_hidden_host.hide_set(True)

settings().scope = "SCENE"
settings().max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["HiddenGNHost"].has_error and rows_by_name()["HiddenGNHost"].budget_status == "COUNT_ERROR"
assert state().error_count == 1 and state().overall_status == "INCOMPLETE"

reset()
vh = cube("HiddenVertHost")
vc = cube("HiddenVertChild")
vc.parent = vh
vh.instance_type = "VERTS"
vh.hide_set(True)
settings().scope = "SCENE"
settings().max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["HiddenVertHost"].has_error and rows_by_name()["HiddenVertHost"].budget_status == "COUNT_ERROR"
assert state().error_count == 1 and state().overall_status == "INCOMPLETE"

reset()
p_assets = bpy.data.collections.new("ParticleAssets")
bpy.context.scene.collection.children.link(p_assets)
p_piece = cube("ParticlePiece")
for uc in list(p_piece.users_collection):
    uc.objects.unlink(p_piece)
p_assets.objects.link(p_piece)
bpy.context.view_layer.layer_collection.children["ParticleAssets"].exclude = True

emitter = cube("ParticleEmitter")
pmod = emitter.modifiers.new("HairInst", "PARTICLE_SYSTEM")
pset = pmod.particle_system.settings
pset.type = "HAIR"
pset.count = 5
pset.render_type = "OBJECT"
pset.instance_object = p_piece
emitter.hide_set(True)
settings().scope = "SCENE"
settings().max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert rows_by_name()["ParticleEmitter"].has_error and rows_by_name()["ParticleEmitter"].budget_status == "COUNT_ERROR"
assert state().error_count == 1 and state().overall_status == "INCOMPLETE"
case("Issues 2 & 3: hidden source kept in SCENE total; hidden collection instancers use [Base]; hidden GN/verts/particles report COUNT_ERROR")


# Review Issue 5: Unrendered instancer geometry (show_self / show_instancer_for_viewport=False) excluded for VERTS and Particles
# For Host.instance_type='VERTS' with show_instancer_for_viewport=False, Blender omits Host from
# depsgraph.object_instances completely, while visible Child appears as its original object
# (is_instance=False, show_self=True: 12 tris) plus 8 vertex instances (8 * 12 = 96 tris) = 108 tris.
# Easy Polycount merges Child's original and 8 instances into 1 row ("Child ×9", unit_tris=12).
reset()
host5 = cube("Host")
child5 = cube("Child")
child5.parent = host5
host5.instance_type = "VERTS"
host5.show_instancer_for_viewport = False
bpy.context.view_layer.update()

settings().scope = "VISIBLE"
settings().basis = "EVALUATED"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 108, f"Issue 5: expected 108 (Child 12 + 8*12) without Host mesh, got {state().total_tris}"
assert len(state().rows) == 1
r_c5 = rows_by_name()["Child"]
assert (
    r_c5.instance_count == 9
    and r_c5.tris == 108
    and r_c5.unit_tris == 12
    and "\u00d79" in r_c5.display_name
)

# Re-enabling show_instancer_for_viewport adds Host's own 12 tris -> 120 across 2 rows
host5.show_instancer_for_viewport = True
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 120 and len(state().rows) == 2 and "Host" in rows_by_name()

# In SCENE scope with show_instancer_for_viewport=False, Host's suppressed mesh is still not added
host5.show_instancer_for_viewport = False
bpy.context.view_layer.update()
settings().scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 108 and len(state().rows) == 1

# Particle emitter with show_instancer_for_viewport=False vs True:
# Unlike Child above, PartCube5 lives in an excluded collection (PartColl5.exclude=True), so its
# original object is not in depsgraph.object_instances—only its 5 particle instances (5*12=60).
# Meanwhile Emitter5 appears in depsgraph.object_instances with is_instance=False, show_self=False
# when show_instancer_for_viewport=False (for particle drawing), so obeying show_self excludes it.
reset()
p_coll5 = bpy.data.collections.new("PartColl5")
bpy.context.scene.collection.children.link(p_coll5)
p_inst5 = cube("PartCube5")
for uc in list(p_inst5.users_collection):
    uc.objects.unlink(p_inst5)
p_coll5.objects.link(p_inst5)
bpy.context.view_layer.layer_collection.children["PartColl5"].exclude = True

emit5 = cube("Emitter5")
pmod5 = emit5.modifiers.new("Part5", "PARTICLE_SYSTEM")
pset5 = pmod5.particle_system.settings
pset5.type = "HAIR"
pset5.count = 5
pset5.render_type = "OBJECT"
pset5.instance_object = p_inst5
emit5.show_instancer_for_viewport = False
bpy.context.view_layer.update()

settings().scope = "VISIBLE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 60, f"Issue 5 particles: expected 5*12=60, got {state().total_tris}"
r_p5 = rows_by_name()["PartCube5"]
assert "Emitter5" not in rows_by_name() and r_p5.instance_count == 5 and r_p5.unit_tris == 12

emit5.show_instancer_for_viewport = True
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 72 and "Emitter5" in rows_by_name()
case("Issue 5: instancer self-geometry obeys show_self / show_instancer_for_viewport for vertex instancers and particles")


# Review Issue 4 & 7: ID.session_uid matching across delete/recreate/rename (source & fallback) + parent collection hide_select inheritance
reset()
settings().auto_update = False
old_rock = cube("Rock")
old_uid = old_rock.session_uid
assert old_uid != 0
keeper = cube("Keeper", location=(3, 0, 0))
assert bpy.ops.epc.refresh() == {"FINISHED"}
rock_idx = [r.object_name for r in state().rows].index("Rock")

# 4a: Delete local "Rock" and create a brand-new local "Rock" -> stale row must NOT select the new object
bpy.data.objects.remove(old_rock, do_unlink=True)
new_rock = mesh_with_n_tris("Rock", 20)
assert new_rock.session_uid != old_uid
select(keeper)
assert bpy.ops.epc.select_object(index=rock_idx) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == keeper

# 4b: Rename object A away and rename object B to A's old name -> row for A still selects A via session_uid
reset()
settings().auto_update = False
obj_a = cube("PropA")
obj_b = mesh_with_n_tris("PropB", 20)
assert bpy.ops.epc.refresh() == {"FINISHED"}
idx_a = [r.object_name for r in state().rows].index("PropA")
obj_a.name = "PropA_Renamed"
obj_b.name = "PropA"
assert bpy.ops.epc.select_object(index=idx_a) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == obj_a

# 4c: Delete fallback instancer Empty and create a new Empty with the same name -> stale row must NOT select replacement
reset()
settings().auto_update = False
ex_src_c = bpy.data.collections.new("ExclFallbackSrc")
bpy.context.scene.collection.children.link(ex_src_c)
ex_mesh = cube("ExclFallbackMesh")
for uc in list(ex_mesh.users_collection):
    uc.objects.unlink(ex_mesh)
ex_src_c.objects.link(ex_mesh)
bpy.context.view_layer.layer_collection.children["ExclFallbackSrc"].exclude = True

fb_old = bpy.data.objects.new("PlacerEmpty", None)
fb_old.instance_type = "COLLECTION"
fb_old.instance_collection = ex_src_c
bpy.context.collection.objects.link(fb_old)
keep_fb = cube("KeepFB")
assert bpy.ops.epc.refresh() == {"FINISHED"}
ex_row_idx = [r.object_name for r in state().rows].index("ExclFallbackMesh")

bpy.data.objects.remove(fb_old, do_unlink=True)
fb_new = bpy.data.objects.new("PlacerEmpty", None)
bpy.context.collection.objects.link(fb_new)
select(keep_fb)
assert bpy.ops.epc.select_object(index=ex_row_idx) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == keep_fb

# 7: Parent collection hide_select=True blocks child collection selection unless another selectable path exists
reset()
locked_parent = bpy.data.collections.new("LockedParent")
locked_parent.hide_select = True
bpy.context.scene.collection.children.link(locked_parent)
child_under_locked = bpy.data.collections.new("ChildUnderLocked")
child_under_locked.hide_select = False
locked_parent.children.link(child_under_locked)

deep_obj = cube("DeepSelectableTest")
for uc in list(deep_obj.users_collection):
    uc.objects.unlink(deep_obj)
child_under_locked.objects.link(deep_obj)
anchor_obj = cube("AnchorObj", location=(2, 0, 0))
select(anchor_obj)

assert bpy.ops.epc.refresh() == {"FINISHED"}
deep_idx = [r.object_name for r in state().rows].index("DeepSelectableTest")
assert bpy.ops.epc.select_object(index=deep_idx) == {"CANCELLED"}
assert bpy.context.view_layer.objects.active == anchor_obj

alt_open_coll = bpy.data.collections.new("AltSelectablePath")
bpy.context.scene.collection.children.link(alt_open_coll)
alt_open_coll.objects.link(deep_obj)
assert bpy.ops.epc.select_object(index=deep_idx) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == deep_obj
case("Issues 4 & 7: session_uid prevents wrong selection after delete/rename; parent collection hide_select inherits with multi-path support")


# Review Issue 6: COLLECTION scope includes hidden objects, obeys is_evaluated for hide_viewport, and separates unevaluated [Base] rows
reset()
grp_coll = bpy.data.collections.new("TargetGroup")
bpy.context.scene.collection.children.link(grp_coll)
grp_sub = bpy.data.collections.new("TargetSub")
grp_coll.children.link(grp_sub)
grp_excl = bpy.data.collections.new("TargetExcluded")
grp_coll.children.link(grp_excl)
bpy.context.view_layer.layer_collection.children["TargetGroup"].children["TargetExcluded"].exclude = True

c_vis6 = cube("CollVis")
c_eye6 = cube("CollEyeHidden")
c_eye6.modifiers.new("Subd", "SUBSURF").levels = 1  # 48 tris evaluated
c_eye6.hide_set(True)
c_vp6 = cube("CollVpHidden")
c_vp6.modifiers.new("Subd", "SUBSURF").levels = 1  # 48 tris when evaluated data exists
c_vp6.hide_viewport = True
for o, dest in ((c_vis6, grp_coll), (c_eye6, grp_sub), (c_vp6, grp_sub)):
    for uc in list(o.users_collection):
        uc.objects.unlink(o)
    dest.objects.link(o)

# Never-evaluated object created directly inside an excluded subcollection (layer_collection.exclude=True)
c_excl6 = bpy.data.objects.new("CollExclUneval", c_vis6.data.copy())
c_excl6.modifiers.new("Subd", "SUBSURF").levels = 1  # 12 tris unevaluated base
grp_excl.objects.link(c_excl6)

_outside6 = cube("OutsideObj", location=(5, 0, 0))

dg_pre6 = bpy.context.evaluated_depsgraph_get()
assert not c_excl6.evaluated_get(dg_pre6).is_evaluated, (
    f"Expected CollExclUneval to be unevaluated before collection targeting, "
    f"got is_evaluated={c_excl6.evaluated_get(dg_pre6).is_evaluated}"
)

s = settings()
s.scope = "COLLECTION"
s.target_collection = grp_coll
s.basis = "EVALUATED"
s.max_tris = 10_000
assert bpy.ops.epc.refresh() == {"FINISHED"}

dg6 = bpy.context.evaluated_depsgraph_get()
vl_ptrs6 = epc.counting.collect_view_layer_ptrs(bpy.context.view_layer)
vp_eval6 = c_vp6.evaluated_get(dg6)
assert c_vp6.as_pointer() in vl_ptrs6 and vp_eval6.is_evaluated and len(vp_eval6.data.polygons) == 24, (
    f"Premise changed for CollVpHidden: expected evaluated 24-face mesh in view_layer, got "
    f"in_vl={c_vp6.as_pointer() in vl_ptrs6}, is_evaluated={vp_eval6.is_evaluated}, "
    f"faces={len(vp_eval6.data.polygons)}"
)
assert c_excl6.as_pointer() not in vl_ptrs6, (
    "Premise changed for CollExclUneval: excluded collection object unexpectedly present in view_layer.objects"
)

rmap6 = rows_by_name()
assert set(rmap6) == {"CollVis", "CollEyeHidden", "CollVpHidden", "CollExclUneval"}, set(rmap6)
assert not rmap6["CollVis"].is_hidden and not rmap6["CollVis"].is_unevaluated and rmap6["CollVis"].tris == 12
assert rmap6["CollEyeHidden"].is_hidden and not rmap6["CollEyeHidden"].is_unevaluated and rmap6["CollEyeHidden"].tris == 48
assert rmap6["CollVpHidden"].is_hidden and not rmap6["CollVpHidden"].is_unevaluated and rmap6["CollVpHidden"].tris == 48
assert rmap6["CollExclUneval"].is_hidden and rmap6["CollExclUneval"].is_unevaluated and rmap6["CollExclUneval"].tris == 12
assert state().object_count == 3 and state().total_tris == 108
assert state().unevaluated_count == 1 and state().unevaluated_tris == 12
assert state().overall_status == "INCOMPLETE"

s.basis = "ORIGINAL"
assert set(rows_by_name()) == {"CollVis", "CollEyeHidden", "CollVpHidden", "CollExclUneval"}
assert state().object_count == 4 and state().total_tris == 48 and state().unevaluated_count == 0

# Also verify an in-view-layer hide_viewport=True object that has never been evaluated (is_evaluated=False)
grp_never6 = bpy.data.collections.new("TargetNeverEval")
bpy.context.scene.collection.children.link(grp_never6)
c_vp_never6 = bpy.data.objects.new("CollVpNeverEval", c_vis6.data.copy())
c_vp_never6.modifiers.new("Subd", "SUBSURF").levels = 1
c_vp_never6.hide_viewport = True
grp_never6.objects.link(c_vp_never6)

dg_never6 = bpy.context.evaluated_depsgraph_get()
vl_ptrs_never6 = epc.counting.collect_view_layer_ptrs(bpy.context.view_layer)
vp_never_eval6 = c_vp_never6.evaluated_get(dg_never6)
assert c_vp_never6.as_pointer() in vl_ptrs_never6 and not vp_never_eval6.is_evaluated, (
    f"Premise changed for CollVpNeverEval: expected in_vl=True and is_evaluated=False, got "
    f"in_vl={c_vp_never6.as_pointer() in vl_ptrs_never6}, is_evaluated={vp_never_eval6.is_evaluated}"
)
res_never6 = epc.counting.count_scene(
    bpy.context.scene,
    bpy.context.view_layer,
    dg_never6,
    scope="COLLECTION",
    target_collection=grp_never6,
    basis="EVALUATED",
    max_tris=10_000,
)
assert (
    len(res_never6.rows) == 1
    and res_never6.rows[0].object_name == "CollVpNeverEval"
    and res_never6.rows[0].is_hidden
    and res_never6.rows[0].is_unevaluated
    and res_never6.rows[0].tris == 12
    and res_never6.object_count == 0
    and res_never6.total_tris == 0
    and res_never6.unevaluated_count == 1
    and res_never6.unevaluated_tris == 12
    and res_never6.overall_status == "INCOMPLETE"
)
case("Issue 6: COLLECTION scope includes hidden objects, obeys is_evaluated for hide_viewport, and separates unevaluated [Base] counts")


# Immediate post-delete (before view_layer.update()): view_layer.objects may contain None
reset()
s = settings()
s.auto_update = False
s.scope = "VISIBLE"
s.basis = "EVALUATED"
del_immediate_a = cube("DelImmediateA")
keep_immediate_b = cube("KeepImmediateB", location=(3, 0, 0))
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 24
idx_del_a = [r.object_name for r in state().rows].index("DelImmediateA")
idx_keep_b = [r.object_name for r in state().rows].index("KeepImmediateB")

# 1) Select right after remove (before view_layer.update() and before refresh)
bpy.data.objects.remove(del_immediate_a, do_unlink=True)
assert bpy.ops.epc.select_object(index=idx_del_a) == {"CANCELLED"}
assert bpy.ops.epc.select_object(index=idx_keep_b) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == keep_immediate_b
assert keep_immediate_b.select_get(view_layer=bpy.context.view_layer)

# 2) Refresh (EVALUATED) + select_object right after remove (before view_layer.update())
del_eval_c = cube("DelImmediateEval")
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 24
bpy.data.objects.remove(del_eval_c, do_unlink=True)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().object_count == 1 and state().total_tris == 12
assert [r.object_name for r in state().rows] == ["KeepImmediateB"]
assert bpy.ops.epc.select_object(index=0) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == keep_immediate_b

# 3) Refresh (ORIGINAL) + count_scene + select_object right after remove (before view_layer.update())
s.basis = "ORIGINAL"
del_orig_d = cube("DelImmediateOrig")
select(keep_immediate_b)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 24
assert list(epc.counting.iter_objects([None, keep_immediate_b, None])) == [keep_immediate_b]
bpy.data.objects.remove(del_orig_d, do_unlink=True)
res_vis = epc.counting.count_scene(
    bpy.context.scene,
    bpy.context.view_layer,
    None,
    scope="VISIBLE",
    basis="ORIGINAL",
)
assert res_vis.total_tris == 12 and [r.object_name for r in res_vis.rows] == ["KeepImmediateB"]
res_sel = epc.counting.count_scene(
    bpy.context.scene,
    bpy.context.view_layer,
    None,
    scope="SELECTED",
    basis="ORIGINAL",
)
assert res_sel.total_tris == 12 and [r.object_name for r in res_sel.rows] == ["KeepImmediateB"]
res_scn = epc.counting.count_scene(
    bpy.context.scene,
    bpy.context.view_layer,
    None,
    scope="SCENE",
    basis="ORIGINAL",
)
assert res_scn.total_tris == 12 and [r.object_name for r in res_scn.rows] == ["KeepImmediateB"]
res_col = epc.counting.count_scene(
    bpy.context.scene,
    bpy.context.view_layer,
    None,
    scope="COLLECTION",
    target_collection=bpy.context.collection,
    basis="ORIGINAL",
)
assert res_col.total_tris == 12 and [r.object_name for r in res_col.rows] == ["KeepImmediateB"]
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().object_count == 1 and state().total_tris == 12
assert bpy.ops.epc.select_object(index=0) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == keep_immediate_b

# 4) Remove + link a new object (None still remains in view_layer.objects before update)
s.basis = "EVALUATED"
del_link_e = cube("DelBeforeLink")
assert bpy.ops.epc.refresh() == {"FINISHED"}
bpy.data.objects.remove(del_link_e, do_unlink=True)
_added_before_update = mesh_with_n_tris("AddedBeforeUpdate", 20)
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert "DelBeforeLink" not in rows_by_name() and "KeepImmediateB" in rows_by_name()
keep_row_idx = [r.object_name for r in state().rows].index("KeepImmediateB")
assert bpy.ops.epc.select_object(index=keep_row_idx) == {"FINISHED"}
assert bpy.context.view_layer.objects.active == keep_immediate_b
case("Post-delete None in view_layer.objects: refresh and select_object succeed before view_layer.update()")


# R2-1: Counts exceeding 32-bit signed int (2,147,483,647) + atomic state update on error
reset()
s = settings()
s.auto_update = False
s.max_tris = 10_000
big_a = cube("BigA")
big_b = cube("BigB", location=(3, 0, 0))


def huge_mesh_counter(obj, _mesh, _is_eval):
    if obj is not None and obj.name == "BigA":
        return epc.counting.MeshCounts(
            tris=2_400_000_000,
            verts=1_200_000_000,
            faces=2_400_000_000,
            edges=3_600_000_000,
        )
    return epc.counting.MeshCounts(
        tris=600_000_000,
        verts=300_000_000,
        faces=600_000_000,
        edges=900_000_000,
    )


huge_res = epc.props.sync_wm_state(mesh_counter=huge_mesh_counter)
assert huge_res is not None
assert state().object_count == 2
assert state().total_tris == 3_000_000_000
assert state().total_verts == 1_500_000_000
assert state().total_faces == 3_000_000_000
assert state().total_edges == 4_500_000_000
assert state().overall_status == "OVER"
rmap_big = rows_by_name()
assert rmap_big["BigA"].tris == 2_400_000_000 and abs(rmap_big["BigA"].share_pct - 80.0) < 1e-4
assert rmap_big["BigB"].tris == 600_000_000 and abs(rmap_big["BigB"].share_pct - 20.0) < 1e-4

big_csv = OUT / "overflow_64bit.csv"
assert bpy.ops.epc.export_csv(filepath=str(big_csv)) == {"FINISHED"}
with open(big_csv, encoding="utf-8-sig", newline="") as fh:
    big_csv_rows = list(csv.reader(fh))
assert big_csv_rows[1][0] == "BigA"
assert big_csv_rows[1][3:8] == ["2400000000", "1200000000", "2400000000", "3600000000", "80.00"]
assert big_csv_rows[2][0] == "BigB"
assert big_csv_rows[2][3:8] == ["600000000", "300000000", "600000000", "900000000", "20.00"]

# Malformed second row must not leave wm_state half-overwritten
valid_rec = huge_res.rows[0]
bad_rec = epc.counting.RowRecord(
    **{**valid_rec.__dict__, "object_name": "BrokenRow", "tris": "not_an_int"}
)
bad_res = epc.counting.SceneCountResult(
    **{**huge_res.__dict__, "rows": [valid_rec, bad_rec], "all_rows": [valid_rec, bad_rec]}
)
caught_bad = False
try:
    epc.props.apply_count_result(state(), bad_res, scope="VISIBLE", basis="EVALUATED")
except (TypeError, ValueError):
    caught_bad = True
assert caught_bad, "Expected apply_count_result to reject non-integer count"
assert state().total_tris == 3_000_000_000
assert [r.object_name for r in state().rows] == ["BigA", "BigB"]
case("R2-1: counts above 2^31-1 display and export accurately without partial list corruption")


# R2-2: Hidden Geometry Nodes without instances count evaluated mesh instead of COUNT_ERROR
def _make_passthrough_gn(name: str):
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_i = ng.nodes.new("NodeGroupInput")
    n_o = ng.nodes.new("NodeGroupOutput")
    ng.links.new(n_i.outputs[0], n_o.inputs[0])
    return ng


reset()
s = settings()
s.auto_update = False
s.scope = "SCENE"
s.max_tris = 10_000
gn_pass = cube("GNPassCube")
gn_pass_mod = gn_pass.modifiers.new("GN", "NODES")
gn_pass_mod.node_group = _make_passthrough_gn("PassThroughGN_A")
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 12 and state().overall_status == "OK"

gn_pass.hide_set(True)
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
r_gn_pass = rows_by_name()["GNPassCube"]
assert (
    state().object_count == 1
    and state().total_tris == 12
    and state().error_count == 0
    and state().unevaluated_count == 0
    and state().overall_status == "OK"
    and r_gn_pass.tris == 12
    and r_gn_pass.faces == 6
    and r_gn_pass.is_hidden
    and not r_gn_pass.is_unevaluated
    and not r_gn_pass.has_error
), snapshot()

# Hidden from the very start (before first view_layer.update)
reset()
s = settings()
s.auto_update = False
s.scope = "SCENE"
s.max_tris = 10_000
gn_start_hid = cube("GNStartHidden")
gn_start_mod = gn_start_hid.modifiers.new("GN", "NODES")
gn_start_mod.node_group = _make_passthrough_gn("PassThroughGN_B")
gn_start_hid.hide_set(True)
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
r_gn_start = rows_by_name()["GNStartHidden"]
assert (
    state().object_count == 1
    and state().total_tris == 12
    and state().error_count == 0
    and state().overall_status == "OK"
    and r_gn_start.tris == 12
    and r_gn_start.is_hidden
    and not r_gn_start.has_error
), snapshot()
case("R2-2: hidden Geometry Nodes without instances count normally instead of reporting COUNT_ERROR")


# R2-3: Hidden child of vertex instancer retains its standalone body in COLLECTION scope
reset()
s = settings()
s.auto_update = False
s.max_tris = 10_000
child_col_r2 = bpy.data.collections.new("ChildColR2")
bpy.context.scene.collection.children.link(child_col_r2)
v_host_r2 = cube("VHostR2")
v_child_r2 = cube("VChildR2")
for uc in list(v_child_r2.users_collection):
    uc.objects.unlink(v_child_r2)
child_col_r2.objects.link(v_child_r2)
v_child_r2.parent = v_host_r2
v_host_r2.instance_type = "VERTS"
bpy.context.view_layer.update()

s.scope = "COLLECTION"
s.target_collection = child_col_r2
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().object_count == 1 and state().total_tris == 12 and not rows_by_name()["VChildR2"].is_hidden

v_child_r2.hide_set(True)
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
r_vc_r2 = rows_by_name()["VChildR2"]
assert (
    state().object_count == 1
    and state().total_tris == 12
    and state().unevaluated_count == 0
    and state().error_count == 0
    and state().overall_status == "OK"
    and r_vc_r2.tris == 12
    and r_vc_r2.is_hidden
    and not r_vc_r2.is_unevaluated
    and not r_vc_r2.has_error
), snapshot()
case("R2-3: hidden child of vertex instancer keeps its 12-triangle hidden row in COLLECTION scope")


# R2-4: Excluded source assets for Particle Systems and Geometry Nodes do not duplicate as [Base] in SCENE scope
reset()
s = settings()
s.auto_update = False
s.max_tris = 10_000
p_coll_r2 = bpy.data.collections.new("PartCollR2")
bpy.context.scene.collection.children.link(p_coll_r2)
p_src_r2 = cube("PartSrcR2")
for uc in list(p_src_r2.users_collection):
    uc.objects.unlink(p_src_r2)
p_coll_r2.objects.link(p_src_r2)
bpy.context.view_layer.layer_collection.children["PartCollR2"].exclude = True

emit_r2 = cube("EmitterR2")
ps_r2 = emit_r2.modifiers.new("PartR2", "PARTICLE_SYSTEM").particle_system.settings
ps_r2.type = "HAIR"
ps_r2.count = 5
ps_r2.render_type = "OBJECT"
ps_r2.instance_object = p_src_r2
bpy.context.view_layer.update()

s.scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    state().total_tris == 72
    and state().object_count == 2
    and len(state().rows) == 2
    and state().unevaluated_count == 0
    and state().unevaluated_tris == 0
    and state().overall_status == "OK"
    and rows_by_name()["PartSrcR2"].instance_count == 5
    and rows_by_name()["PartSrcR2"].tris == 60
), snapshot()

emit_r2.show_instancer_for_viewport = False
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    state().total_tris == 60
    and state().object_count == 1
    and len(state().rows) == 1
    and state().unevaluated_count == 0
    and state().overall_status == "OK"
), snapshot()

# Same consistency for Geometry Nodes instancing an excluded collection asset in SCENE scope
reset()
s = settings()
s.auto_update = False
s.max_tris = 10_000
gn_coll_r2 = bpy.data.collections.new("GNCollR2")
bpy.context.scene.collection.children.link(gn_coll_r2)
gn_src_r2 = cube("GNSrcR2")
for uc in list(gn_src_r2.users_collection):
    uc.objects.unlink(gn_src_r2)
gn_coll_r2.objects.link(gn_src_r2)
bpy.context.view_layer.layer_collection.children["GNCollR2"].exclude = True

gn_host_r2 = mesh_obj("GNHostR2", [(0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0)], [(0, 1, 2, 3)])
gn_mod_r2 = gn_host_r2.modifiers.new("ScatterR2", "NODES")
gn_tree_r2 = bpy.data.node_groups.new("ScatterTreeR2", "GeometryNodeTree")
gn_tree_r2.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
gn_tree_r2.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
n_in_r2 = gn_tree_r2.nodes.new("NodeGroupInput")
n_out_r2 = gn_tree_r2.nodes.new("NodeGroupOutput")
n_iop_r2 = gn_tree_r2.nodes.new("GeometryNodeInstanceOnPoints")
n_oi_r2 = gn_tree_r2.nodes.new("GeometryNodeObjectInfo")
n_oi_r2.inputs["Object"].default_value = gn_src_r2
n_oi_r2.inputs["As Instance"].default_value = True
gn_tree_r2.links.new(n_in_r2.outputs[0], n_iop_r2.inputs["Points"])
gn_tree_r2.links.new(n_oi_r2.outputs["Geometry"], n_iop_r2.inputs["Instance"])
gn_tree_r2.links.new(n_iop_r2.outputs["Instances"], n_out_r2.inputs[0])
gn_mod_r2.node_group = gn_tree_r2
bpy.context.view_layer.update()

s.scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    state().total_tris == 48
    and state().object_count == 2
    and len(state().rows) == 2
    and state().unevaluated_count == 0
    and state().overall_status == "OK"
    and rows_by_name()["GNSrcR2"].instance_count == 4
    # The GN host outputs only instances, so its own row has 0 triangles (same in VISIBLE scope).
    and rows_by_name()["GNHostR2"].tris == 0
    and not rows_by_name()["GNSrcR2"].is_unevaluated
), snapshot()
case("R2-4: excluded particle and Geometry Nodes asset definitions are not duplicated as unevaluated [Base] rows in SCENE scope")


# R2-5: ViewLayer pointer identity check detects delete + same-name replacement
reset()
s = settings()
s.auto_update = False
cube("VLIdentCube")
sc_vl = bpy.context.scene
vl_orig = bpy.context.view_layer
orig_vl_name = vl_orig.name
orig_vl_ptr = vl_orig.as_pointer()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert not epc.props.is_state_stale(bpy.context) and state().last_view_layer_ptr == orig_vl_ptr

vl_replacement = sc_vl.view_layers.new("TempReplacementVL")
if bpy.context.window is not None:
    bpy.context.window.view_layer = vl_replacement
    sc_vl.view_layers.remove(vl_orig)
    vl_replacement.name = orig_vl_name
    assert bpy.context.view_layer.name == orig_vl_name
    assert epc.props.is_state_stale(bpy.context) and epc.props.is_state_stale(), (
        "Replaced ViewLayer with same name must be detected as stale"
    )
    assert not bpy.ops.epc.select_object.poll() and not bpy.ops.epc.export_csv.poll()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert not epc.props.is_state_stale(bpy.context)
    assert state().last_view_layer_ptr == vl_replacement.as_pointer()
else:
    sc_vl.view_layers.remove(vl_orig)
    vl_replacement.name = orig_vl_name
    with bpy.context.temp_override(scene=sc_vl, view_layer=vl_replacement):
        assert epc.props.is_state_stale(bpy.context)
        assert not bpy.ops.epc.select_object.poll() and not bpy.ops.epc.export_csv.poll()
        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert not epc.props.is_state_stale(bpy.context)
        assert state().last_view_layer_ptr == vl_replacement.as_pointer()
case("R2-5: replacing a ViewLayer with a new ViewLayer of the same name marks counts stale via pointer identity")


# R2-6: Multi-window deferred auto-refresh preserves reserved (scene, view_layer) target across _timer_tick
reset()
sc_win_a = bpy.context.scene
sc_win_a.name = "WinAScene"
sc_win_a.epc_settings.auto_update = True
cube("WinACube")
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 12 and state().last_scene_uid == sc_win_a.session_uid

sc_win_b = bpy.data.scenes.new("WinBScene")
sc_win_b.epc_settings.auto_update = True
col_b1 = bpy.data.collections.new("ColWinB1")
col_b2 = bpy.data.collections.new("ColWinB2")
sc_win_b.collection.children.link(col_b1)
sc_win_b.collection.children.link(col_b2)
obj_b1 = bpy.data.objects.new("ObjWinB1", make_n_tris_mesh("MeshWinB1", 20))
obj_b2 = bpy.data.objects.new("ObjWinB2", make_n_tris_mesh("MeshWinB2", 35))
col_b1.objects.link(obj_b1)
col_b2.objects.link(obj_b2)

vl_b1 = sc_win_b.view_layers[0]
vl_b1.name = "WinB_VL1"
vl_b2 = sc_win_b.view_layers.new("WinB_VL2")
# A new scene that no window shows has layer_collection=None until its ViewLayer is updated.
vl_b1.update()
vl_b1.layer_collection.children["ColWinB2"].exclude = True  # 20 tris on WinB_VL1
vl_b2.layer_collection.children["ColWinB1"].exclude = True  # 35 tris on WinB_VL2

# Active context stays on WinAScene (simulating _timer_tick running under Window 0's context)
assert bpy.context.scene == sc_win_a
epc.handlers.schedule_auto_refresh(
    scene=sc_win_b,
    view_layer=vl_b2,
    delay=0.05,
    defer=True,
)
pending_t = epc.handlers.get_pending_target()
assert (
    pending_t is not None
    and pending_t.scene_uid == sc_win_b.session_uid
    and pending_t.view_layer_name == "WinB_VL2"
    and pending_t.view_layer_ptr == vl_b2.as_pointer()
)
assert state().total_tris == 12, "deferred refresh must not execute before timer tick"

epc.handlers._pending_deadline = 0.0
assert epc.handlers._timer_tick() is None
assert state().total_tris == 35, f"expected WinB_VL2 (35 tris), got {state().total_tris}"
assert state().last_scene_uid == sc_win_b.session_uid and state().last_scene_name == "WinBScene"
assert state().last_view_layer_name == "WinB_VL2" and state().last_view_layer_ptr == vl_b2.as_pointer()
assert epc.props.is_state_stale(bpy.context), "Window A must show outdated state when list holds Window B counts"
assert not epc.props.is_state_stale(scene=sc_win_b, view_layer=vl_b2)
assert epc.props.is_state_stale(scene=sc_win_b, view_layer=vl_b1)

# If the reserved ViewLayer is deleted (even if replaced by a same-name ViewLayer), _timer_tick is a no-op
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert state().total_tris == 12 and state().last_scene_uid == sc_win_a.session_uid
epc.handlers.schedule_auto_refresh(
    scene=sc_win_b,
    view_layer=vl_b2,
    delay=0.05,
    defer=True,
)
# Create the replacement first: Blender may otherwise reuse the freed address, and ViewLayer
# has no session_uid, so the two would be indistinguishable and this test would be flaky.
vl_b2_same_name = sc_win_b.view_layers.new("WinB_VL2_New")
sc_win_b.view_layers.remove(vl_b2)
vl_b2_same_name.name = "WinB_VL2"
epc.handlers._pending_deadline = 0.0
assert epc.handlers._timer_tick() is None
assert state().total_tris == 12 and state().last_scene_uid == sc_win_a.session_uid

# If the reserved Scene is deleted (even if replaced by a same-name Scene), _timer_tick is a no-op
epc.handlers.schedule_auto_refresh(
    scene=sc_win_b,
    view_layer=vl_b1,
    delay=0.05,
    defer=True,
)
bpy.data.scenes.remove(sc_win_b)
sc_b_same_name = bpy.data.scenes.new("WinBScene")
sc_b_same_name.name = "WinBScene"
epc.handlers._pending_deadline = 0.0
assert epc.handlers._timer_tick() is None
assert state().total_tris == 12 and state().last_scene_uid == sc_win_a.session_uid
epc.handlers.stop_timer()
case("R2-6: schedule_auto_refresh preserves reserved (scene, view_layer) for _timer_tick and skips deleted targets")


# R3-1 (A1): Excluded object referenced by GN Object Info without instancing stays unevaluated (INCOMPLETE)
def _attach_gn_object_info(host_obj, target_obj, *, as_instance: bool, mode: str):
    ng = bpy.data.node_groups.new(f"R3ObjInfo_{mode}_{int(as_instance)}", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in = ng.nodes.new("NodeGroupInput")
    n_out = ng.nodes.new("NodeGroupOutput")
    n_oi = ng.nodes.new("GeometryNodeObjectInfo")
    n_oi.inputs["Object"].default_value = target_obj
    n_oi.inputs["As Instance"].default_value = as_instance
    if mode == "none":
        ng.links.new(n_in.outputs[0], n_out.inputs[0])
    elif mode == "loc":
        n_sp = ng.nodes.new("GeometryNodeSetPosition")
        ng.links.new(n_in.outputs[0], n_sp.inputs["Geometry"])
        ng.links.new(n_oi.outputs["Location"], n_sp.inputs["Offset"])
        ng.links.new(n_sp.outputs[0], n_out.inputs[0])
    elif mode == "instance":
        n_iop = ng.nodes.new("GeometryNodeInstanceOnPoints")
        ng.links.new(n_in.outputs[0], n_iop.inputs["Points"])
        ng.links.new(n_oi.outputs["Geometry"], n_iop.inputs["Instance"])
        ng.links.new(n_iop.outputs["Instances"], n_out.inputs[0])
    else:
        raise ValueError(mode)
    mod = host_obj.modifiers.new("GN_R3", "NODES")
    mod.node_group = ng
    return mod


for gn_mode in ("loc", "none"):
    for as_inst_flag in (False, True):
        reset()
        s = settings()
        s.auto_update = False
        s.scope = "SCENE"
        s.basis = "EVALUATED"
        s.max_tris = 10_000

        ex_coll_r3 = bpy.data.collections.new("Ex")
        bpy.context.scene.collection.children.link(ex_coll_r3)
        ex_cube_r3 = bpy.data.objects.new("ExCube", make_n_tris_mesh("ExCubeMesh", 12))
        ex_coll_r3.objects.link(ex_cube_r3)
        bpy.context.view_layer.layer_collection.children["Ex"].exclude = True
        bpy.context.view_layer.update()

        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert (
            state().total_tris == 0
            and state().unevaluated_count == 1
            and state().unevaluated_tris == 12
            and state().overall_status == "INCOMPLETE"
            and rows_by_name()["ExCube"].is_unevaluated
        ), snapshot()

        host_r3 = cube("Host")
        _attach_gn_object_info(host_r3, ex_cube_r3, as_instance=as_inst_flag, mode=gn_mode)
        bpy.context.view_layer.update()

        assert bpy.ops.epc.refresh() == {"FINISHED"}
        rmap_r3 = rows_by_name()
        assert "ExCube" in rmap_r3 and "Host" in rmap_r3, (gn_mode, as_inst_flag, snapshot())
        assert (
            rmap_r3["ExCube"].is_unevaluated
            and rmap_r3["ExCube"].is_hidden
            and rmap_r3["ExCube"].tris == 12
            and not rmap_r3["Host"].is_unevaluated
            and rmap_r3["Host"].tris == 12
            and state().object_count == 1
            and state().total_tris == 12
            and state().unevaluated_count == 1
            and state().unevaluated_tris == 12
            and state().overall_status == "INCOMPLETE"
        ), (gn_mode, as_inst_flag, snapshot())

# Conversely, when GN actually places ExCube as instances on Host's 8 vertices, ExCube is an asset (no [Base] dup)
reset()
s = settings()
s.auto_update = False
s.scope = "SCENE"
s.basis = "EVALUATED"
s.max_tris = 10_000
ex_coll_inst = bpy.data.collections.new("ExPlaced")
bpy.context.scene.collection.children.link(ex_coll_inst)
ex_cube_inst = cube("ExPlacedCube")
for uc in list(ex_cube_inst.users_collection):
    uc.objects.unlink(ex_cube_inst)
ex_coll_inst.objects.link(ex_cube_inst)
bpy.context.view_layer.layer_collection.children["ExPlaced"].exclude = True
host_inst = cube("HostPlacer")
_attach_gn_object_info(host_inst, ex_cube_inst, as_instance=True, mode="instance")
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    state().total_tris == 96
    and state().unevaluated_count == 0
    and state().overall_status == "OK"
    and rows_by_name()["ExPlacedCube"].instance_count == 8
    and not rows_by_name()["ExPlacedCube"].is_unevaluated
), snapshot()

# Disabled particle modifier referencing an excluded object also does not hide the unevaluated object
reset()
s = settings()
s.auto_update = False
s.scope = "SCENE"
s.basis = "EVALUATED"
s.max_tris = 10_000
ex_pcoll_r3 = bpy.data.collections.new("ExPartR3")
bpy.context.scene.collection.children.link(ex_pcoll_r3)
ex_psrc_r3 = cube("ExPartCubeR3")
for uc in list(ex_psrc_r3.users_collection):
    uc.objects.unlink(ex_psrc_r3)
ex_pcoll_r3.objects.link(ex_psrc_r3)
bpy.context.view_layer.layer_collection.children["ExPartR3"].exclude = True
emit_zero_r3 = cube("EmitZeroR3")
pmod_zero_r3 = emit_zero_r3.modifiers.new("PartZeroR3", "PARTICLE_SYSTEM")
pset_zero_r3 = pmod_zero_r3.particle_system.settings
pset_zero_r3.type = "HAIR"
pset_zero_r3.count = 0
pset_zero_r3.render_type = "OBJECT"
pset_zero_r3.instance_object = ex_psrc_r3
bpy.context.view_layer.update()
assert bpy.ops.epc.refresh() == {"FINISHED"}
assert (
    "ExPartCubeR3" in rows_by_name()
    and rows_by_name()["ExPartCubeR3"].is_unevaluated
    and state().unevaluated_count == 1
    and state().unevaluated_tris == 12
    and state().overall_status == "INCOMPLETE"
), snapshot()
case("R3-1: excluded objects referenced without actual instance placement stay unevaluated (INCOMPLETE)")


# R3-2 (A2): Manual refresh cancels pending auto-refresh; scene/view-layer switch drops unshown pending targets
reset()
sc_r3_a = bpy.context.scene
sc_r3_a.name = "R3SceneA"
sc_r3_a.epc_settings.auto_update = True
cube("R3ACube")  # 12 tris

sc_r3_b = bpy.data.scenes.new("R3SceneB")
sc_r3_b.epc_settings.auto_update = False
sc_r3_b_obj = bpy.data.objects.new("R3BMesh", make_n_tris_mesh("R3BMeshData", 20))
sc_r3_b.collection.objects.link(sc_r3_b_obj)
sc_r3_b.view_layers[0].update()

epc.handlers.schedule_auto_refresh(
    scene=sc_r3_a,
    view_layer=sc_r3_a.view_layers[0],
    delay=10.0,
    defer=True,
)
assert epc.handlers.get_pending_target() is not None

if bpy.context.window is not None:
    bpy.context.window.scene = sc_r3_b
    sc_r3_b.view_layers[0].update()
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert epc.handlers.get_pending_target() is None, "manual refresh must cancel pending reservation"
    assert state().last_scene_name == "R3SceneB" and state().total_tris == 20
    assert not epc.props.is_state_stale(bpy.context)
    epc.handlers._pending_deadline = 0.0
    assert epc.handlers._timer_tick() is None
    assert state().last_scene_name == "R3SceneB" and state().total_tris == 20
    assert not epc.props.is_state_stale(bpy.context), "expired Scene A timer must not overwrite Scene B list"
else:
    with bpy.context.temp_override(scene=sc_r3_b, view_layer=sc_r3_b.view_layers[0]):
        assert bpy.ops.epc.refresh() == {"FINISHED"}
        assert epc.handlers.get_pending_target() is None
        assert state().last_scene_name == "R3SceneB" and state().total_tris == 20
        assert not epc.props.is_state_stale(bpy.context)
        epc.handlers._pending_deadline = 0.0
        assert epc.handlers._timer_tick() is None
        assert state().last_scene_name == "R3SceneB" and state().total_tris == 20
        assert not epc.props.is_state_stale(bpy.context)

# Function-level checks for window visibility of pending (scene, view_layer) across scene/view-layer switches
vl_a_main = sc_r3_a.view_layers[0]
vl_a_alt = sc_r3_a.view_layers.new("R3SceneA_VL2")
vl_b_main = sc_r3_b.view_layers[0]

epc.handlers.schedule_auto_refresh(
    scene=sc_r3_a,
    view_layer=vl_a_main,
    delay=10.0,
    defer=True,
)
assert epc.handlers.get_pending_target() is not None

# Still shown in one of two windows -> preserved
mock_wins_still_shown = [
    types.SimpleNamespace(scene=sc_r3_a, view_layer=vl_a_main),
    types.SimpleNamespace(scene=sc_r3_b, view_layer=vl_b_main),
]
assert epc.handlers.is_target_shown_in_windows(
    epc.handlers.get_pending_target(),
    windows=mock_wins_still_shown,
)
assert not epc.handlers.cancel_unshown_pending_refresh(windows=mock_wins_still_shown)
assert epc.handlers.get_pending_target() is not None

# Switched to another ViewLayer in the same scene (no window shows vl_a_main) -> cancelled
mock_wins_diff_vl = [types.SimpleNamespace(scene=sc_r3_a, view_layer=vl_a_alt)]
assert not epc.handlers.is_target_shown_in_windows(
    epc.handlers.get_pending_target(),
    windows=mock_wins_diff_vl,
)
assert epc.handlers.cancel_unshown_pending_refresh(windows=mock_wins_diff_vl)
assert epc.handlers.get_pending_target() is None

# Switched to auto-off Scene B via _on_window_scene_changed -> cancelled even before manual refresh
epc.handlers.schedule_auto_refresh(
    scene=sc_r3_a,
    view_layer=vl_a_main,
    delay=10.0,
    defer=True,
)
assert epc.handlers.get_pending_target() is not None
if bpy.context.window is not None:
    bpy.context.window.scene = sc_r3_b
    epc.handlers._on_window_scene_changed()
else:
    assert epc.handlers.cancel_unshown_pending_refresh(
        windows=[types.SimpleNamespace(scene=sc_r3_b, view_layer=vl_b_main)]
    )
assert epc.handlers.get_pending_target() is None
epc.handlers._pending_deadline = 0.0
assert epc.handlers._timer_tick() is None
assert state().last_scene_name == "R3SceneB" and state().total_tris == 20
epc.handlers.stop_timer()
case("R3-2: manual refresh and scene/view-layer switches cancel stale pending auto-refresh reservations")


# R3-3 (B1 & B2): Mechanical ja_JP / en_US translation coverage check for UI names, tooltips, and reports
reset()
view_prefs = bpy.context.preferences.view
prev_lang = view_prefs.language
prev_iface = view_prefs.use_translate_interface
prev_tips = view_prefs.use_translate_tooltips


def _has_japanese_chars(text: str) -> bool:
    return any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" for ch in text)


def _const_str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


try:
    view_prefs.language = "en_US"
    view_prefs.use_translate_interface = True
    view_prefs.use_translate_tooltips = True

    registered_classes = (*epc.props.CLASSES, *epc.ops.CLASSES, *epc.ui.CLASSES)
    base_rna_prop_ids = set()
    for base_cls in (
        bpy.types.PropertyGroup,
        bpy.types.Operator,
        bpy.types.Panel,
        bpy.types.UIList,
    ):
        base_rna_prop_ids.update(base_cls.bl_rna.properties.keys())

    ui_names_and_labels: set[str] = set()
    tooltip_descriptions: set[str] = set()
    checked_prop_count = 0

    for cls in registered_classes:
        for attr_name in ("bl_label", "bl_category"):
            val = getattr(cls, attr_name, "")
            if isinstance(val, str) and val:
                ui_names_and_labels.add(val)
        for desc_val in (
            getattr(cls, "bl_description", ""),
            getattr(cls.bl_rna, "description", ""),
        ):
            if isinstance(desc_val, str) and desc_val:
                tooltip_descriptions.add(desc_val)

        for prop in cls.bl_rna.properties:
            if prop.identifier in base_rna_prop_ids or prop.is_hidden or prop.is_skip_save:
                continue
            checked_prop_count += 1
            assert prop.translation_context == ctxt, (
                f"{cls.__name__}.{prop.identifier} expected translation_context={ctxt!r}, "
                f"got {prop.translation_context!r}"
            )
            assert prop.name, f"{cls.__name__}.{prop.identifier} has empty name"
            assert prop.description, f"{cls.__name__}.{prop.identifier} has empty description"
            ui_names_and_labels.add(prop.name)
            tooltip_descriptions.add(prop.description)
            if prop.type == "ENUM":
                for item in prop.enum_items:
                    assert item.name, f"{cls.__name__}.{prop.identifier}.{item.identifier} empty name"
                    assert item.description, (
                        f"{cls.__name__}.{prop.identifier}.{item.identifier} empty description"
                    )
                    ui_names_and_labels.add(item.name)
                    tooltip_descriptions.add(item.description)

    # Also mechanically extract UI labels, CSV headers, and operator report templates from addon AST
    addon_dir = pathlib.Path(epc.__file__).resolve().parent
    ui_tree = ast.parse((addon_dir / "ui.py").read_text(encoding="utf-8"))
    ops_tree = ast.parse((addon_dir / "ops.py").read_text(encoding="utf-8"))
    counting_tree = ast.parse((addon_dir / "counting.py").read_text(encoding="utf-8"))

    for tree in (ui_tree, ops_tree):
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in {"iface", "iface_"} and node.args:
                s_val = _const_str(node.args[0])
                if s_val:
                    ui_names_and_labels.add(s_val)
            elif isinstance(fn, ast.Attribute) and fn.attr in {"label", "operator", "prop"}:
                kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
                tr_node = kw_map.get("translate")
                if isinstance(tr_node, ast.Constant) and tr_node.value is False:
                    continue
                if "text" in kw_map:
                    t_val = _const_str(kw_map["text"])
                    if t_val:
                        ui_names_and_labels.add(t_val)

    for mapping in (epc.ops.STATUS_LABELS, epc.ops.SCOPE_LABELS):
        for val in mapping.values():
            if val:
                ui_names_and_labels.add(val)

    report_templates: set[str] = set()
    for node in ast.walk(ops_tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "report"
            and len(node.args) >= 2
        ):
            for sub in ast.walk(node.args[1]):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id in {"iface", "iface_"}
                    and sub.args
                ):
                    s_val = _const_str(sub.args[0])
                    if s_val:
                        report_templates.add(s_val)

    for node in ast.walk(counting_tree):
        if isinstance(node, ast.FunctionDef) and node.name in {
            "check_object_instance_selectable",
            "check_object_selectable",
        }:
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Return)
                    and isinstance(sub.value, ast.Tuple)
                    and len(sub.value.elts) == 2
                ):
                    s_val = _const_str(sub.value.elts[1])
                    if s_val:
                        report_templates.add(s_val)

    assert checked_prop_count >= 12, checked_prop_count  # 11 scene settings + 1 object budget (user-facing)
    # Floors only guard against the collectors silently finding nothing; the real check is below.
    assert len(tooltip_descriptions) >= 20, len(tooltip_descriptions)
    assert len(report_templates) >= 10, len(report_templates)
    print(f"R3-3 collected: props={checked_prop_count} names={len(ui_names_and_labels)} tooltips={len(tooltip_descriptions)} reports={len(report_templates)}")

    # Short UI words must stay in EasyPolycount context only (never overriding Blender's "*" context)
    default_ctxt = bpy.app.translations.contexts.default
    ja_table = epc.translations.TRANSLATIONS["ja_JP"]
    for short_word in ("Visible", "Over", "Select", "OK", "Warning", "Name"):
        assert (default_ctxt, short_word) not in ja_table, short_word

    intentional_en = {"Easy Polycount", "Polycount"}

    view_prefs.language = "ja_JP"
    view_prefs.use_translate_interface = True
    view_prefs.use_translate_tooltips = True

    # 1. All UI names and labels translate in EasyPolycount context (except intentional English names)
    for msgid in sorted(ui_names_and_labels):
        ja_str = bpy.app.translations.pgettext_iface(msgid, ctxt)
        assert epc.translations.iface(msgid) == ja_str
        if msgid in intentional_en:
            assert ja_str == msgid, f"{msgid!r} must stay in English, got {ja_str!r}"
        else:
            assert ja_str != msgid and _has_japanese_chars(ja_str), (
                f"Untranslated UI name/label ({ctxt}): {msgid!r} -> {ja_str!r}"
            )

    # 2. All descriptions (property, enum-item, operator bl_description) translate via pgettext_tip ("*")
    for desc in sorted(tooltip_descriptions):
        ja_tip = bpy.app.translations.pgettext_tip(desc)
        assert ja_tip != desc and _has_japanese_chars(ja_tip), (
            f"Untranslated tooltip (default context): {desc!r} -> {ja_tip!r}"
        )

    # 3. All operator report strings translate and format cleanly in ja_JP
    sample_kwargs = {
        "count": 1,
        "tris": "12",
        "name": "Cube",
        "instancer": "Inst",
        "source": "Src",
        "filename": "out.csv",
        "error": "OSError",
    }
    for tpl in sorted(report_templates):
        ja_tpl = epc.translations.iface(tpl)
        assert ja_tpl != tpl and _has_japanese_chars(ja_tpl), (
            f"Untranslated operator report: {tpl!r} -> {ja_tpl!r}"
        )
        rendered_ja = ja_tpl.format(**sample_kwargs)
        assert _has_japanese_chars(rendered_ja), rendered_ja

    cube("I18nCheckCube")
    assert bpy.ops.epc.refresh() == {"FINISHED"}

    # Switch back to en_US: all names, tooltips, and reports resolve back to English
    view_prefs.language = "en_US"
    for msgid in sorted(ui_names_and_labels):
        assert bpy.app.translations.pgettext_iface(msgid, ctxt) == msgid, msgid
        assert epc.translations.iface(msgid) == msgid, msgid
    for desc in sorted(tooltip_descriptions):
        assert bpy.app.translations.pgettext_tip(desc) == desc, desc
    for tpl in sorted(report_templates):
        assert epc.translations.iface(tpl) == tpl, tpl
finally:
    view_prefs.language = prev_lang
    view_prefs.use_translate_interface = prev_iface
    view_prefs.use_translate_tooltips = prev_tips
case("R3-3: mechanical bl_rna/AST audit confirms complete ja_JP UI, default-context tooltips, reports, and en_US fallback")


# R4-1: GN "Collection Info" places only members Blender expands; a hide_viewport member stays
# a standalone unevaluated row (not silently treated as an instance asset). Empty collection
# instances must agree.
def _r4_move_to(obj, coll):
    for uc in list(obj.users_collection):
        uc.objects.unlink(obj)
    coll.objects.link(obj)


def _r4_setup(hide_mode):
    reset()
    settings().auto_update = False
    ex = bpy.data.collections.new("R4Ex")
    bpy.context.scene.collection.children.link(ex)
    a = cube("R4ExA")
    b = cube("R4ExB")
    _r4_move_to(a, ex)
    _r4_move_to(b, ex)
    if hide_mode == "hide_viewport":
        b.hide_viewport = True
    elif hide_mode == "hide_set":
        b.hide_set(True)  # must happen before the collection is excluded
    bpy.context.view_layer.layer_collection.children["R4Ex"].exclude = True
    return ex, b


def _r4_gn_host(ex):
    host = mesh_obj("R4Host", [(0, 0, 0)], [])
    tree = bpy.data.node_groups.new("R4CollInfo", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in = tree.nodes.new("NodeGroupInput")
    n_out = tree.nodes.new("NodeGroupOutput")
    n_ci = tree.nodes.new("GeometryNodeCollectionInfo")
    n_ci.inputs["Collection"].default_value = ex
    n_ci.inputs["Separate Children"].default_value = False
    n_iop = tree.nodes.new("GeometryNodeInstanceOnPoints")
    tree.links.new(n_in.outputs[0], n_iop.inputs["Points"])
    tree.links.new(n_ci.outputs[0], n_iop.inputs["Instance"])
    tree.links.new(n_iop.outputs[0], n_out.inputs[0])
    host.modifiers.new("R4GN", "NODES").node_group = tree
    return host


def _r4_placed_names():
    dg = bpy.context.evaluated_depsgraph_get()
    return {i.object.original.name for i in dg.object_instances if i.is_instance}


# hide_viewport member: Blender does not place R4ExB
ex4, _b4 = _r4_setup("hide_viewport")
_r4_gn_host(ex4)
bpy.context.view_layer.update()
assert _r4_placed_names() == {"R4ExA"}, _r4_placed_names()
settings().scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rb = rows_by_name()
assert (
    state().total_tris == 12
    and rb["R4ExA"].tris == 12 and not rb["R4ExA"].is_unevaluated
    and "R4ExB" in rb and rb["R4ExB"].is_unevaluated and rb["R4ExB"].tris == 12
    and state().unevaluated_count == 1
    and state().overall_status == "INCOMPLETE"
), snapshot()

# hide_set member: Blender still places R4ExB, so both are counted through the instancer
ex4, _b4 = _r4_setup("hide_set")
_r4_gn_host(ex4)
bpy.context.view_layer.update()
assert _r4_placed_names() == {"R4ExA", "R4ExB"}, _r4_placed_names()
settings().scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rb = rows_by_name()
assert (
    state().total_tris == 24
    and not rb["R4ExA"].is_unevaluated and not rb["R4ExB"].is_unevaluated
    and state().unevaluated_count == 0
    and state().overall_status == "OK"
), snapshot()

# Empty collection instance with the same hide_viewport member: R4ExB is never placed, so it is
# reported once as unevaluated (not dropped, not double-counted) and the total stays INCOMPLETE.
ex4, _b4 = _r4_setup("hide_viewport")
r4_empty = bpy.data.objects.new("R4Empty", None)
r4_empty.instance_type = "COLLECTION"
r4_empty.instance_collection = ex4
bpy.context.scene.collection.objects.link(r4_empty)
bpy.context.view_layer.update()
assert _r4_placed_names() == {"R4ExA"}, _r4_placed_names()
settings().scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rb = rows_by_name()
assert (
    state().total_tris == 12
    and rb["R4ExA"].tris == 12 and not rb["R4ExA"].is_unevaluated
    and rb["R4ExB"].is_unevaluated and rb["R4ExB"].tris == 12
    and len([r for r in state().rows if r.object_name == "R4ExB"]) == 1
    and state().overall_status == "INCOMPLETE"
), snapshot()
case("R4-1: GN Collection Info / Empty instances treat only members Blender places as instance assets")


# R4-2: a manual recount cancels only the reservation it supersedes or one no window shows;
# another window's pending refresh survives the real bpy.ops.epc.refresh() path.
reset()
r4_sa = bpy.context.scene
r4_sa.name = "R4A"
r4_sa.epc_settings.auto_update = True
cube("R4ACube")
r4_sb = bpy.data.scenes.new("R4B")
r4_sb.epc_settings.auto_update = False
r4_sb.collection.objects.link(bpy.data.objects.new("R4BCube", bpy.data.objects["R4ACube"].data.copy()))
r4_sb.view_layers[0].update()
_orig_shown = epc.handlers.is_target_shown_in_windows
try:
    # Window A (scene R4A) stays open in another window: its reservation must survive.
    epc.handlers.is_target_shown_in_windows = lambda target, wm=None, *, windows=None: True
    epc.handlers.schedule_auto_refresh(scene=r4_sa, view_layer=r4_sa.view_layers[0], delay=10, defer=True)
    bpy.context.window.scene = r4_sb
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert state().last_scene_name == "R4B"
    pt = epc.handlers.get_pending_target()
    assert pt is not None and pt.scene_name == "R4A", "manual refresh of R4B must keep R4A's reservation"

    # A manual recount of the reserved target itself supersedes it.
    bpy.context.window.scene = r4_sa
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert epc.handlers.get_pending_target() is None

    # A reservation no window shows is dropped by an unrelated manual recount.
    epc.handlers.is_target_shown_in_windows = lambda target, wm=None, *, windows=None: False
    epc.handlers.schedule_auto_refresh(scene=r4_sa, view_layer=r4_sa.view_layers[0], delay=10, defer=True)
    bpy.context.window.scene = r4_sb
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert epc.handlers.get_pending_target() is None

    # If the reserved target's window closes before the deadline, the timer must not
    # overwrite the list (GUI path; forced on here because -b skips the window check).
    assert bpy.ops.epc.refresh() == {"FINISHED"} and state().last_scene_name == "R4B"
    epc.handlers.is_target_shown_in_windows = lambda target, wm=None, *, windows=None: True
    epc.handlers.schedule_auto_refresh(scene=r4_sa, view_layer=r4_sa.view_layers[0], delay=10, defer=True)
    assert epc.handlers.get_pending_target() is not None
    epc.handlers.is_target_shown_in_windows = lambda target, wm=None, *, windows=None: False
    epc.handlers._force_timer_window_check = True
    epc.handlers._pending_deadline = 0.0
    assert epc.handlers._timer_tick() is None
    assert state().last_scene_name == "R4B", "closed window's reservation must not overwrite the list"
finally:
    epc.handlers._force_timer_window_check = False
    epc.handlers.is_target_shown_in_windows = _orig_shown
    epc.handlers.stop_timer()
case("R4-2: manual refresh keeps another window's reservation; superseded, unshown or closed-window ones are dropped")


# R4-3: a collection-instance Empty used inside a GN instance tree with
# show_instancer_for_viewport=False is absent from object_instances (only its leaf is listed);
# it must not be expanded again as an unevaluated duplicate.
for r4_show in (False, True):
    reset()
    settings().auto_update = False
    r4_ca = bpy.data.collections.new("R4NA")
    r4_cb = bpy.data.collections.new("R4NB")
    bpy.context.scene.collection.children.link(r4_ca)
    bpy.context.scene.collection.children.link(r4_cb)
    _r4_move_to(cube("R4NCube"), r4_ca)
    r4_ne = bpy.data.objects.new("R4NEmpty", None)
    r4_ne.instance_type = "COLLECTION"
    r4_ne.instance_collection = r4_ca
    r4_ne.show_instancer_for_viewport = r4_show
    r4_cb.objects.link(r4_ne)
    bpy.context.view_layer.layer_collection.children["R4NA"].exclude = True
    bpy.context.view_layer.layer_collection.children["R4NB"].exclude = True
    r4_nh = mesh_obj("R4NHost", [(0, 0, 0)], [])
    r4_tree = bpy.data.node_groups.new("R4ObjInfo", "GeometryNodeTree")
    r4_tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    r4_tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    r4_i = r4_tree.nodes.new("NodeGroupInput")
    r4_o = r4_tree.nodes.new("NodeGroupOutput")
    r4_oi = r4_tree.nodes.new("GeometryNodeObjectInfo")
    r4_oi.inputs["Object"].default_value = r4_ne
    r4_oi.inputs["As Instance"].default_value = True
    r4_iop = r4_tree.nodes.new("GeometryNodeInstanceOnPoints")
    r4_tree.links.new(r4_i.outputs[0], r4_iop.inputs["Points"])
    r4_tree.links.new(r4_oi.outputs["Geometry"], r4_iop.inputs["Instance"])
    r4_tree.links.new(r4_iop.outputs[0], r4_o.inputs[0])
    r4_nh.modifiers.new("R4NGN", "NODES").node_group = r4_tree
    bpy.context.view_layer.update()
    settings().scope = "SCENE"
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert (
        state().total_tris == 12
        and state().unevaluated_count == 0
        and state().overall_status == "OK"
        and len([r for r in state().rows if r.object_name == "R4NCube"]) == 1
    ), (r4_show, snapshot())
case("R4-3: GN-placed nested collection Empty (show_instancer off/on) is not re-expanded as an unevaluated duplicate")


# R6-1: same nesting as R4-3, plus a hide_viewport cube beside the placed one. Blender never
# places it, so it must stay one unevaluated row instead of vanishing with an OK status.
#
for r4_show in (False, True):
    reset()
    settings().auto_update = False
    r4_ca = bpy.data.collections.new("R4NA")
    r4_cb = bpy.data.collections.new("R4NB")
    bpy.context.scene.collection.children.link(r4_ca)
    bpy.context.scene.collection.children.link(r4_cb)
    _r4_move_to(cube("R4NCube"), r4_ca)
    r6_hidden = cube("R6Hidden")
    _r4_move_to(r6_hidden, r4_ca)
    r6_hidden.hide_viewport = True
    r4_ne = bpy.data.objects.new("R4NEmpty", None)
    r4_ne.instance_type = "COLLECTION"
    r4_ne.instance_collection = r4_ca
    r4_ne.show_instancer_for_viewport = r4_show
    r4_cb.objects.link(r4_ne)
    bpy.context.view_layer.layer_collection.children["R4NA"].exclude = True
    bpy.context.view_layer.layer_collection.children["R4NB"].exclude = True
    r4_nh = mesh_obj("R4NHost", [(0, 0, 0)], [])
    r4_tree = bpy.data.node_groups.new("R4ObjInfo", "GeometryNodeTree")
    r4_tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    r4_tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    r4_i = r4_tree.nodes.new("NodeGroupInput")
    r4_o = r4_tree.nodes.new("NodeGroupOutput")
    r4_oi = r4_tree.nodes.new("GeometryNodeObjectInfo")
    r4_oi.inputs["Object"].default_value = r4_ne
    r4_oi.inputs["As Instance"].default_value = True
    r4_iop = r4_tree.nodes.new("GeometryNodeInstanceOnPoints")
    r4_tree.links.new(r4_i.outputs[0], r4_iop.inputs["Points"])
    r4_tree.links.new(r4_oi.outputs["Geometry"], r4_iop.inputs["Instance"])
    r4_tree.links.new(r4_iop.outputs[0], r4_o.inputs[0])
    r4_nh.modifiers.new("R4NGN", "NODES").node_group = r4_tree
    bpy.context.view_layer.update()
    settings().scope = "SCENE"
    assert bpy.ops.epc.refresh() == {"FINISHED"}
    assert (
        state().total_tris == 12
        and state().unevaluated_count == 1 and state().unevaluated_tris == 12
        and state().overall_status == "INCOMPLETE"
        and len([r for r in state().rows if r.object_name == "R4NCube"]) == 1
        and [r.is_unevaluated for r in state().rows if r.object_name == "R6Hidden"] == [True]
    ), (r4_show, snapshot())
case("R6-1: hidden mesh inside a GN-placed collection Empty stays an unevaluated row")


# R5-1: one-pass collection labels must match Object.users_collection, including objects in
# several/nested collections, excluded collections, another scene, and no collection at all.
reset()
settings().auto_update = False
r5_p = bpy.data.collections.new("R5Parent")
r5_c = bpy.data.collections.new("R5Child")
r5_x = bpy.data.collections.new("R5Excluded")
bpy.context.scene.collection.children.link(r5_p)
r5_p.children.link(r5_c)
bpy.context.scene.collection.children.link(r5_x)
r5_multi = cube("R5Multi")
r5_p.objects.link(r5_multi)
r5_c.objects.link(r5_multi)
r5_nested = cube("R5Nested")
_r4_move_to(r5_nested, r5_c)
r5_excl = cube("R5Excl")
_r4_move_to(r5_excl, r5_x)
r5_other = bpy.data.scenes.new("R5Other")
r5_other.collection.objects.link(r5_nested)
bpy.context.view_layer.layer_collection.children["R5Excluded"].exclude = True
r5_loose = bpy.data.objects.new("R5Loose", r5_multi.data)
bpy.context.view_layer.update()
r5_labels = epc.counting.build_collection_labels()
for r5_o in (r5_multi, r5_nested, r5_excl, r5_loose):
    r5_want = "; ".join(sorted(c.name for c in r5_o.users_collection))
    assert r5_labels.get(r5_o.as_pointer(), "") == r5_want, (r5_o.name, r5_want)
settings().scope = "SCENE"
assert bpy.ops.epc.refresh() == {"FINISHED"}
rb = rows_by_name()
assert rb["R5Multi"].collections_label == "R5Child; R5Parent; Scene Collection"
assert rb["R5Nested"].collections_label == "R5Child; Scene Collection"
assert rb["R5Excl"].collections_label == "R5Excluded"
case("R5-1: one-pass collection labels match Object.users_collection")


# A10. Performance benchmark: 1,000 objects (unshared meshes), 1,024,000 triangles
reset()
settings().auto_update = False
grid_w, grid_h = 32, 16  # 512 quads = 1,024 triangles per object -> 1,024,000 triangles across 1,000 objects
g_verts = [(float(x), float(y), 0.0) for y in range(grid_h + 1) for x in range(grid_w + 1)]
g_faces = [
    (
        y * (grid_w + 1) + x,
        y * (grid_w + 1) + (x + 1),
        (y + 1) * (grid_w + 1) + (x + 1),
        (y + 1) * (grid_w + 1) + x,
    )
    for y in range(grid_h)
    for x in range(grid_w)
]
proto_mesh = bpy.data.meshes.new("BenchProto")
proto_mesh.from_pydata(g_verts, [], g_faces)
proto_mesh.update()

bench_objs = []
scene_coll = bpy.context.scene.collection
for i in range(1000):
    me = proto_mesh.copy()
    obj = bpy.data.objects.new(f"Bench_{i:04d}", me)
    scene_coll.objects.link(obj)
    bench_objs.append(obj)
bpy.data.meshes.remove(proto_mesh)

# Prime Blender's initial scene depsgraph build, then time Easy Polycount's manual recount
bpy.context.evaluated_depsgraph_get()
t_manual_0 = time.perf_counter()
assert bpy.ops.epc.refresh() == {"FINISHED"}
manual_ms = (time.perf_counter() - t_manual_0) * 1000.0
assert state().object_count == 1000 and state().total_tris == 1_024_000

# Single-object topology edit that changes triangle count + auto-refresh timing
settings().auto_update = True
assert state().total_tris == 1_024_000
target_me = bench_objs[0].data
t_auto_0 = time.perf_counter()
bm = bmesh.new()
bm.from_mesh(target_me)
bm.faces.ensure_lookup_table()
bmesh.ops.poke(bm, faces=[bm.faces[0]])  # 1 quad (2 tris) -> 4 tris (+2 tris)
bm.to_mesh(target_me)
bm.free()
target_me.update()
bpy.context.view_layer.update()
auto_ms = (time.perf_counter() - t_auto_0) * 1000.0
assert state().total_tris == 1_024_002, f"A10 auto-update did not recount edited mesh: {state().total_tris}"
assert state().last_elapsed_ms > 0.0 and not state().auto_paused

print(
    f"PERF A10 (1,000 unshared objects / 1,024,000 tris): "
    f"manual={manual_ms:.1f} ms (limit 500 ms), single-edit auto={auto_ms:.1f} ms (limit 100 ms)",
    flush=True,
)
assert manual_ms <= 500.0, f"A10 manual refresh exceeded 500 ms: {manual_ms:.1f} ms"
assert auto_ms <= 100.0, f"A10 single-object auto refresh exceeded 100 ms: {auto_ms:.1f} ms"
case("A10: 1,000 unshared objects / 1,024,000 tris within 500 ms manual and 100 ms auto targets")

print(f"PASS EASY_POLYCOUNT {len(passed)} scenarios", flush=True)
