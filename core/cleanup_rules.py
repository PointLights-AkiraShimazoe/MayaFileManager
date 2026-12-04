# -*- coding: utf-8 -*-
"""シーンクリーンアップの判別（プリセットごと）の形。

プリセットの規則 = {プラグイン名(小文字): {"name", "remove"}, ..., "__cleanup__": {項目: 選択}}
項目と選択:
  usd       "remove"（A: ノードを消す） / "require"（B: mayaUsd を読み込む） / "keep"（何もしない）
  techenum  "remove" / "keep"
  locknode  "remove" / "keep"
"""
from core.i18n import tr

CLEANUP_KEY = "__cleanup__"
ITEMS = ("usd", "techenum", "locknode")


def plugin_rules(rules):
    return {k: v for k, v in (rules or {}).items() if not k.startswith("__")}


def cleanup_rules(rules):
    return dict((rules or {}).get(CLEANUP_KEY) or {})


def with_cleanup(rules, cleanup):
    out = dict(rules or {})
    cl = {k: v for k, v in (cleanup or {}).items() if v}
    if cl:
        out[CLEANUP_KEY] = cl
    else:
        out.pop(CLEANUP_KEY, None)
    return out


def item_title(item):
    return {
        "usd": tr("USD の設定ノード（UsdDefaultSettings）", "USD settings node (UsdDefaultSettings)"),
        "techenum": tr("dx11Shader の参照編集（techniqueEnum）", "dx11Shader reference edits (techniqueEnum)"),
        "locknode": tr("共有ノードのロック解除の行（lockNode）", "Unlock lines on shared nodes (lockNode)"),
        "fps": tr("フレームレートの違い", "Frame rate mismatch"),
    }.get(item, item)


def item_tip(item):
    return {
        "usd": tr("mayaUsd を読み込んだ状態で保存すると自動で作られるノード。mayaUsd が読み込まれていないと "
                  "«Unrecognized node type» が出ます。\nA: ノードを消す ／ B: mayaUsd の requires を足して読み込ませる",
                  "Created automatically when saved with mayaUsd loaded. Without mayaUsd it shows "
                  "\"Unrecognized node type\".\nA: delete the node / B: add a mayaUsd requires"),
        "techenum": tr("参照編集に残った techniqueEnum の定義し直し。今の fx の技法と違うと "
                       "«New enum values … incompatible» が出ます。消しても選んでいる技法の値は残ります",
                       "Stale techniqueEnum redefinitions in reference edits. The selected value stays."),
        "locknode": tr("参照先の «select -ne :共有ノード» の直後の «lockNode -l 0 -lu 1;»。リファレンスでは "
                       "共有ノードを選べず «You must either select the affected nodes…» が出ます。消しても結果は同じです",
                       "\"lockNode -l 0 -lu 1;\" after selecting shared nodes; fails inside references."),
        "fps": tr("参照先と開くファイルのフレームレートが違います（直しません。キーがずれるため）",
                  "The reference has a different frame rate (not changed)."),
    }.get(item, "")


def choices(item, usd_available=True):
    """[(値, 表示)]。先頭は «何もしない»。"""
    if item == "usd":
        out = [("keep", tr("何もしない", "Do nothing")), ("remove", tr("A: ノードを消す", "A: Delete node"))]
        if usd_available:
            out.append(("require", tr("B: mayaUsd を読み込む", "B: Load mayaUsd")))
        return out
    return [("keep", tr("残す", "Keep")), ("remove", tr("消す", "Remove"))]


def choice_text(item, value):
    if value is None:
        return tr("未判別", "Undecided")
    for v, t in choices(item, True):
        if v == value:
            return t
    return str(value)
