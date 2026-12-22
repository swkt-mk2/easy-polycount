# SPDX-License-Identifier: GPL-3.0-or-later
"""English-first UI strings and ja_JP translation tables.

Names, button labels, headers, and operator reports are registered only under the
dedicated `EasyPolycount` context so short words (`Visible`, `Over`, `Select`, etc.)
never collide with Blender's built-in translations.

Property, enum-item, and operator descriptions (tooltips) are translated by Blender
via `TIP_()` using the default context (`"*"`), so descriptions are kept in a separate
table and registered under both `DEFAULT_CONTEXT` and `TRANSLATION_CONTEXT`.
"""

import bpy

TRANSLATION_CONTEXT = "EasyPolycount"
DEFAULT_CONTEXT = bpy.app.translations.contexts.default

_JA_JP_IFACE: dict[str, str] = {
    # Panels (intentionally kept in English)
    "Easy Polycount": "Easy Polycount",
    "Polycount": "Polycount",
    "Scene Budget": "全体の予算",
    # Properties - Scope
    "Scope": "範囲",
    "Visible": "表示中",
    "Selected": "選択中",
    "Entire Scene": "シーン全体",
    "Collection": "コレクション",
    # Properties - Basis
    "Basis": "基準",
    "Evaluated": "適用後",
    "Original": "元のメッシュ",
    "Original (Unevaluated)": "元（未評価）",
    # Properties - Sort & Filter
    "Sort By": "並べ替え",
    "Triangles": "三角形",
    "Vertices": "頂点",
    "Faces": "面",
    "Name": "名前",
    "Edges": "辺",
    "Show Edges": "辺を表示",
    "Filter by Name": "名前で絞り込み",
    "Over / Warning Only": "超過・警告のみ",
    # Properties - Budgets & Auto Update
    "Triangle Budget": "三角形の上限",
    "Vertex Budget": "頂点の上限",
    "Warning Threshold": "警告のしきい値",
    "Object Budget": "選択中の個別予算",
    "Auto": "自動",
    "Update Interval": "更新間隔",
    # Operators
    "Refresh": "更新",
    "Select Object": "オブジェクトを選択",
    "Select": "選択",
    "Focus": "フォーカス",
    "Row Index": "行番号",
    "Export CSV": "CSVに書き出す",
    "Resume Auto": "自動更新を再開",
    # Table headers & badges
    "Tris": "三角形",
    "Verts": "頂点",
    "Share": "割合",
    "Share (%)": "割合",
    "Budget": "予算",
    "Individual Budget": "個別予算",
    "Type": "種類",
    "Status": "状態",
    "Base": "元",
    # Status labels
    "OK": "正常",
    "Warning": "警告",
    "Over": "超過",
    "Unevaluated": "未評価",
    "Incomplete": "未評価あり",
    "Cannot count": "数えられません",
    "Outdated": "古い一覧",
    # Dynamic panel messages & format templates
    "Click Refresh to count": "「更新」を押して集計します",
    "Counted for: {target}": "集計元: {target}",
    "Select a collection to count": "集計するコレクションを指定してください",
    "Switched to manual refresh ({ms:.0f} ms)": "手動更新に切り替えました（{ms:.0f} ms）",
    "Total: {count} objects": "合計 {count} 個",
    "Faces: {faces}   Edges: {edges}": "面 {faces}   辺 {edges}",
    "Faces: {faces}": "面 {faces}",
    "Unevaluated: {count} ({tris} tris from base mesh)": "未評価 {count} 件（元メッシュの値で {tris} 三角形）",
    "Count errors: {count}": "集計エラー {count} 件",
    "Selected Object: {name}": "選択中: {name}",
    "No countable object active": "集計対象のアクティブオブジェクトがありません",
    "Read-only (linked or library override)": "読み取り専用（リンクまたはオーバーライド）",
    "Default values are examples, not official platform limits": "既定値は例です（各プラットフォームの公式上限ではありません）",
    # Operator report templates
    "Counted {count} objects ({tris} triangles)": "{count} 個を集計しました（{tris} 三角形）",
    "Counts are outdated for the current scene or view layer": "現在のシーンまたはビューレイヤーと異なる古い一覧です",
    "Switch to Object Mode to change selection": "選択を切り替えるにはオブジェクトモードにしてください",
    "No row selected": "行が選択されていません",
    "Object '{name}' is in an excluded collection": "'{name}' は除外されたコレクションにあるため選択できません",
    "Object '{name}' is not in the active view layer": "'{name}' は現在のビューレイヤーにないため選択できません",
    "Object '{name}' no longer exists": "'{name}' は既に存在しないため選択できません",
    "Object '{name}' is hidden": "'{name}' は非表示のため選択できません",
    "Object '{name}' is marked unselectable": "'{name}' は選択不可に設定されています",
    "Object '{name}' cannot be selected": "'{name}' は選択できません",
    "Collection containing '{name}' is marked unselectable": "'{name}' を含むコレクションが選択不可に設定されています",
    "Selected instancer '{instancer}' (source '{source}' is not selectable)": "元の '{source}' を選択できないため、生成元の '{instancer}' を選択しました",
    "No 3D Viewport available to focus": "フォーカスできる3Dビューが見つかりません",
    "Exported {count} rows to {filename}": "{count} 行を {filename} に書き出しました",
    "Failed to write CSV: {error}": "CSVを書き出せませんでした: {error}",
}

_JA_JP_TOOLTIPS: dict[str, str] = {
    # Property & enum-item descriptions - Scope
    "Which objects to include in the polygon count": "ポリゴン数を集計する対象の範囲",
    "Objects visible in the current view layer": "現在のビューレイヤーで表示されているオブジェクト",
    "Selected objects in the current view layer": "現在のビューレイヤーで選択しているオブジェクト",
    "All objects in the scene, including hidden ones": "非表示のものも含めたシーン内の全オブジェクト",
    "Objects in the specified collection and its children": "指定したコレクションと子コレクションに含まれるオブジェクト",
    "Target collection to count (includes child collections)": "集計するコレクション（子コレクションも含む）",
    # Property & enum-item descriptions - Basis
    "How meshes are evaluated before counting": "メッシュをどの状態で数えるか",
    "Count evaluated mesh after modifiers and instances": "モディファイア適用後・インスタンス展開後のメッシュを数えます",
    "Count base mesh before modifiers without expanding instances": "モディファイア適用前の元メッシュを数えます（インスタンスは展開しません）",
    # Property & enum-item descriptions - Sort & Filter
    "Sort order for the object list": "一覧の並べ替え順",
    "Sort by triangle count (descending)": "三角形数の多い順",
    "Sort by vertex count (descending)": "頂点数の多い順",
    "Sort by face count (descending)": "面数の多い順",
    "Sort by object name (ascending)": "オブジェクト名の順",
    "Display edge counts in the table and summary": "一覧と合計欄に辺の数を表示します",
    "Show only objects whose name contains this text": "この文字列を名前に含むオブジェクトだけを表示します",
    "Show only objects that reached warning or over-budget status": "個別予算が警告または超過になっているオブジェクトだけを表示します",
    # Property descriptions - Budgets & Auto Update
    "Scene triangle limit (0 = disabled)": "シーン全体の三角形の上限（0で無効）",
    "Scene vertex limit (0 = disabled)": "シーン全体の頂点の上限（0で無効）",
    "Usage percentage at which budget warning starts": "予算に対する使用率がこの割合以上で警告になります",
    "Per-object triangle limit (0 = disabled; compared against 1 copy)": "オブジェクトごとの三角形の上限（0で無効。インスタンスは1個分と比較）",
    "Automatically recount after scene or mesh changes": "シーンやメッシュの変更後に自動で数え直します",
    "Debounce delay in seconds before automatic recount": "操作が止まってから自動更新するまでの待ち時間（秒）",
    # Operator descriptions
    "Recount polygon statistics now": "いまの状態のポリゴン数を数え直します",
    "Select and activate the object on this row": "この行のオブジェクトをアクティブにして選択します",
    "Frame the selected row's object in the 3D Viewport": "選択した行のオブジェクトに3Dビューの視点を寄せます",
    "Row index in the polygon count list (-1 uses the active row)": "一覧の行番号（-1で現在選択中の行）",
    "Export the current polygon count list as a UTF-8 (BOM) CSV file": "現在の一覧をBOM付きUTF-8のCSVファイルに書き出します",
    "Resume automatic updates after an automatic pause": "一時停止した自動更新を再開します",
}

TRANSLATIONS = {
    "ja_JP": {
        **{
            (TRANSLATION_CONTEXT, msgid): msgstr
            for msgid, msgstr in _JA_JP_IFACE.items()
        },
        **{
            (TRANSLATION_CONTEXT, msgid): msgstr
            for msgid, msgstr in _JA_JP_TOOLTIPS.items()
        },
        **{
            (DEFAULT_CONTEXT, msgid): msgstr
            for msgid, msgstr in _JA_JP_TOOLTIPS.items()
        },
    },
}


def iface(msgid: str) -> str:
    """Translate an interface/CSV/report string using Easy Polycount's own context."""
    return bpy.app.translations.pgettext_iface(msgid, TRANSLATION_CONTEXT)


def register_translations() -> None:
    bpy.app.translations.register(__package__, TRANSLATIONS)


def unregister_translations() -> None:
    try:
        bpy.app.translations.unregister(__package__)
    except ValueError:
        pass
