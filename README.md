# Easy Polycount 1.0.0

Easy Polycount is a read-only Blender 5.2+ extension that lists per-object polygon counts in the 3D Viewport Sidebar (`N` -> `Polycount`) and checks them against scene-wide and per-object budgets.

Japanese documentation: [README_ja.md](README_ja.md)

![Easy Polycount panel next to a small low-poly village](store/featured.png)

## Features

- **Per-object table** in `3D Viewport -> Sidebar (N) -> Polycount`: triangles, vertices, faces, optional edges, share of total triangles (`%`), and per-object budget status.
- **Scopes**: `Visible` (default), `Selected`, `Entire Scene` (includes hidden objects dimmed), and `Collection` (recursive, includes hidden objects dimmed).
- **Counting basis**:
  - `Evaluated` (default): counts meshes after modifiers and Geometry Nodes, and expands instances (`×N` grouped under the source object).
  - `Original`: counts base `MESH` data before modifiers without expanding instances (uses live `bmesh` while in Edit Mode).
- **Two-stage budgets**: scene-wide triangle/vertex budgets and per-object triangle budgets with configurable warning threshold (default `80%` warning, `> 100%` over budget).
  - Note: The default scene budget (`10,000` triangles) is only an **example** value and is not an official limit for any specific engine or platform.
- **Manual & automatic refresh**: debounced auto-update (`0.5 s` default) with automatic pause if a recount exceeds `100 ms`.
- **Click to select & Focus**: click an object in the table (or click `Select`) to select and activate it; click `Focus` to frame it in the 3D Viewport.
- **CSV export**: exports UTF-8 with BOM (`.csv`) so Japanese and non-ASCII names open cleanly in Excel. Linked library objects are written in Blender's `name_full` format (e.g., `Rock [props.blend]`) in the `Name` column (and table list) to distinguish them from local objects with the same name.
- **Language**: Displays in Japanese when Blender's interface language (`Edit -> Preferences -> Interface -> Translation -> Language`) is set to Japanese (`ja_JP`), and in English for all other languages. Follows Blender's **Interface** and **Tooltips** translation checkboxes.

## Installation & Usage

1. In Blender 5.2 or newer, open `Edit -> Preferences -> Get Extensions` (or `Add-ons`) -> `Install from Disk...` and select `easy_polycount-1.0.0.zip`. To build the ZIP from this repository, run `blender --command extension build --source-dir addon`.
2. In the 3D Viewport, press `N` and open the **Polycount** tab.
3. Choose **Scope** and **Basis**, or toggle **Auto** / click **Refresh**.
4. Open the **Scene Budget** subpanel to adjust scene triangle/vertex limits and warning percentage (`0` disables a budget).
5. Select an object to set its **Object Budget** at the bottom of the panel (`0` disables). For instanced objects (`×N`), the per-object budget is compared against **1 copy**, while the scene budget is compared against the expanded total.
6. Click **Export CSV** to save the current table.

## Count Definitions & Differences from Blender Statistics

Easy Polycount defines totals as **all placed geometry expanded in the scene**:

- **Triangles**: $\sum (\text{polygon vertices} - 2)$, computed as `len(mesh.loops) - 2 * len(mesh.polygons)` (equivalent to `len(mesh.loop_triangles)`).
- **Vertices**: `len(mesh.vertices)`. UV seams and sharp-normal splits are **not** multiplied.
- **Faces**: `len(mesh.polygons)`.
- **Edges**: `len(mesh.edges)`.

### Why totals can differ from Blender's built-in Statistics

- **Shared meshes (linked duplicates, `Alt+D`)**: Blender's viewport Statistics overlay can count objects sharing the same `Mesh` datablock only once (e.g., two linked cubes report `12` triangles in Statistics). Easy Polycount counts every placed object (`24` triangles across two rows).
- **Instances**: Collection instances, Geometry Nodes instances, and particle instances are expanded and summed in `Evaluated` mode.
- Easy Polycount matches Blender's Statistics only in scenes containing solely `MESH` objects with no shared mesh datablocks and no instances.

## Known Limitations (1.0.0)

- **Read-only**: Easy Polycount never modifies meshes, modifiers, or transforms (no decimation or cleanup tools).
- **Unevaluated hidden objects & instancers**: In Blender 5.2, hidden instancers, objects inside excluded collections, and unevaluated objects with `Disable in Viewports` (`hide_viewport`) enabled are not expanded/evaluated by the dependency graph (for `hide_viewport` objects, if evaluated data remains in the dependency graph, Easy Polycount uses it). In `Entire Scene` and `Collection` scopes (`Evaluated` mode), Easy Polycount shows base-mesh counts for unevaluated objects (including nested `instance_collection` contents for hidden collection instancers) marked with `[Base]`, excludes them from the evaluated total, and reports them separately below the summary (`Unevaluated: N (...)`). Hidden instancers whose counts cannot be determined statically (Geometry Nodes, vertex/face instancers, particles) are reported as `Cannot count`. Overall budget status will not report `OK` while unevaluated objects or count errors exist.
- **Non-mesh object types**: `CURVE`, `SURFACE`, `FONT`, and `META` objects are counted only in `Evaluated` mode when an evaluated mesh is available. In `Original` mode, only `MESH` objects are listed.
- **Linked libraries & Library Overrides**: Per-object budgets are stored on `Object` properties and are read-only for linked library objects and library overrides.
- **Multiple windows with different scenes**: Easy Polycount keeps a single shared list per Blender session. Editing different scenes across multiple windows replaces any pending auto-refresh with the latest edit, so the list shows the last recounted scene and other windows display `Outdated`.
- **Engine vertex splitting**: Vertex counts reflect Blender topology vertices, not GPU/game-engine split vertices.

## Testing

```bash
bash tests/run_tests.sh
```

Builds and validates `dist/easy_polycount-1.0.0.zip`, installs it into a temporary isolated `BLENDER_USER_RESOURCES` directory (never touching your user profile), and runs `tests/smoke.py` in headless Blender.

## Reporting problems

Please open an issue at <https://github.com/swkt-mk2/easy-polycount/issues>, in English or Japanese. Include your Blender version, operating system, the **Scope** and **Basis** settings, and the steps to reproduce the problem. A small `.blend` file helps, but do not attach files you cannot share publicly.

## License

GPL-3.0-or-later. See [addon/LICENSE.txt](addon/LICENSE.txt).
