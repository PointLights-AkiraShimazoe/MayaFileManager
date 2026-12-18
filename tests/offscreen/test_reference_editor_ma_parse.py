# -*- coding: utf-8 -*-
"""リファレンスエディタ（2026-12-16 作り直し）。

* 読み取り: Maya は «file -rdi 1»（宣言）と «file -r … -dr 1»（読み込み）の 2 回書く。
  -r 側の -dr 1 は全リファレンスに付く（ロード状態ではない）。アンロードの印は宣言側の -dr 1
  （実機の .ma で確認）。以前は 2 重に並び、その後は全部アンロードと出ていた
* 変更を保存・リセット・削除の印・ファイルに一括適用・変更を当てて開く（ファイルは書き換えない）"""
import os
import sys
import types
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run
from core import ma_refs

MA = '''//Maya ASCII 2026 scene
requires maya "2026";
file -rdi 1 -ns "hero" -rfn "heroRN" -op "VERS|2027|UVER|undef|CHNG|Mon, Aug 17
, 2026|" -typ "mayaBinary" "D:/Work/SF/assets/chr/Hero/Hero_rig.mb";
file -rdi 2 -ns "acc" -rfn "hero:accRN" -typ "mayaAscii" "D:/Work/SF/assets/chr/Hero/acc.ma";
file -rdi 1 -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/Work/SF/assets/prop/Bag/Bag;v2.mb";
file -rdi 1 -ns "cam" -rfn "camRN" -typ "mayaAscii" "D:/Work/SF/assets/cam/cam_default.ma";
file -r -ns "hero" -dr 1 -rfn "heroRN" -op "VERS|2027|UVER|undef|CHNG|Mon, Aug 17
, 2026|" -typ "mayaBinary" "D:/Work/SF/assets/chr/Hero/Hero_rig.mb";
file -r -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/Work/SF/assets/prop/Bag/Bag;v2.mb";
file -r -ns "cam"
\t\t -dr 1 -rfn "camRN" -typ "mayaAscii" "D:/Work/SF/assets/cam/cam_default.ma";
createNode transform -n "root";
createNode reference -n "heroRN";
\tsetAttr ".ed" -type "dataReferenceEdits" "heroRN" "" 1 2 "|hero:root|hero:ctrl" "translateX" " 1";
createNode reference -n "bagRN";
\tsetAttr ".ed" -type "dataReferenceEdits" "bagRN" "" 0;
createNode reference -n "camRN";
connectAttr "hero:ctrl.tx" "|root.tx";
connectAttr "sharedReferenceNode.sr" "bagRN.sr";
'''


def ops_of(entries):
    return [{"node": e["node"], "orig_path": e["path"], "orig_namespace": e["namespace"],
             "orig_loaded": e["loaded"], "path": e["path"], "namespace": e["namespace"],
             "loaded": e["loaded"], "delete": False} for e in entries]


def step():
    es = ma_refs.parse_text(MA)
    got = [(e["node"], e["namespace"], e["loaded"]) for e in es]
    assert got == [("heroRN", "hero", True), ("bagRN", "bag", False), ("camRN", "cam", True)], got
    assert es[1]["path"] == "D:/Work/SF/assets/prop/Bag/Bag;v2.mb"
    print("parse: OK")

    # ── ファイルへ一括適用 ──
    ops = ops_of(es)
    ops[0]["namespace"] = "heroA"                     # NS
    ops[1]["delete"] = True                           # 削除
    ops[2]["path"] = "D:/Work/SF/assets/cam/cam_v2.ma"   # パス
    ops[2]["loaded"] = False                          # アンロード
    t = ma_refs.apply_to_text(MA, ops)
    es2 = ma_refs.parse_text(t)
    got = [(e["node"], e["namespace"], e["path"].rsplit("/", 1)[-1], e["loaded"]) for e in es2]
    assert got == [("heroRN", "heroA", "Hero_rig.mb", True), ("camRN", "cam", "cam_v2.ma", False)], got
    assert "bagRN" not in t, "削除したリファレンスのノード・接続も消える"
    assert '"|heroA:root|heroA:ctrl"' in t and 'connectAttr "heroA:ctrl.tx"' in t, "旧NS: の参照も直る"
    assert 'file -rdi 2 -ns "acc" -rfn "heroA:accRN"' in t, "入れ子のリファレンスノード名も新しい NS に"
    assert ma_refs.apply_to_text(MA, ops_of(es)) == MA, "変更が無ければそのまま"
    print("apply to text: OK")

    # ── 変更を当てて開く（ファイルは書き換えない）──
    calls = []

    class _Cmds:
        def file(self, *a, **k):
            calls.append((a, tuple(sorted(k.items()))))
            if k.get("q"):
                return False
            return None

        def objExists(self, n):
            return True

        def referenceQuery(self, rn, **k):
            if k.get("isLoaded"):
                return False
            return "D:/x/" + rn
        confirmDialog = None
    maya = types.ModuleType("maya")
    cm = _Cmds()
    sys.modules["maya"] = maya
    sys.modules["maya.cmds"] = cm
    maya.cmds = cm
    try:
        r = eval(ma_refs.open_code("D:/Work/SF/sc03/sh020.ma", ops, "msg"), {})
    finally:
        sys.modules.pop("maya", None)
        sys.modules.pop("maya.cmds", None)
    assert r == "Opened", r
    flat = [(a, dict(k)) for a, k in calls]
    op = [c for c in flat if c[1].get("open")][0]
    assert op[0] == ("D:/Work/SF/sc03/sh020.ma",) and op[1]["loadReferenceDepth"] == "none", op
    assert ((), {"removeReference": True, "referenceNode": "bagRN"}) in flat
    assert (("D:/Work/SF/assets/cam/cam_v2.ma",), {"loadReference": "camRN"}) in flat
    assert (("D:/x/heroRN",), {"edit": True, "namespace": "heroA"}) in flat
    assert ((), {"loadReference": "heroRN"}) in flat               # ロードのものは読み込む
    assert ((), {"loadReference": "camRN"}) not in flat             # アンロード指定は読み込まない
    print("open with changes: OK")

    # 2026-12-18（ユーザー報告）: Maya はアンロードのリファレンスの NS 変更を受け付けない。
    # それで以前は残りが全部止まり、削除もロードもされなかった。1 件の失敗で止めない／NS は読み込んでから
    class _Strict(_Cmds):
        def __init__(s):
            s.loaded = set()
        def file(s, *a, **k):
            calls.append((a, tuple(sorted(k.items()))))
            if k.get("q"):
                return False
            if k.get("loadReference"):
                s.loaded.add(k["loadReference"])
            if k.get("unloadReference"):
                s.loaded.discard(k["unloadReference"])
            if k.get("edit") and "namespace" in k:
                rn = a[0].rsplit("/", 1)[-1]
                if rn not in s.loaded:
                    raise RuntimeError("cannot rename namespace of unloaded reference")
            return None
        def referenceQuery(s, rn, **k):
            if k.get("isLoaded"):
                return rn in s.loaded
            return "D:/x/" + rn
    ops2 = [dict(o) for o in ops]
    for o in ops2:
        if o["node"] == "camRN":
            o["namespace"] = "camB"                     # アンロード指定のまま NS を変える
    calls[:] = []
    cm2 = _Strict()
    sys.modules["maya"] = maya
    sys.modules["maya.cmds"] = cm2
    maya.cmds = cm2
    try:
        r = eval(ma_refs.open_code("D:/Work/SF/sc03/sh020.ma", ops2, "msg"), {})
    finally:
        sys.modules.pop("maya", None)
        sys.modules.pop("maya.cmds", None)
    flat = [(a, dict(k)) for a, k in calls]
    assert ((), {"removeReference": True, "referenceNode": "bagRN"}) in flat, "削除される"
    assert (("D:/x/camRN",), {"edit": True, "namespace": "camB"}) in flat, "アンロード指定でも NS は変わる"
    assert "camRN" not in cm2.loaded and "heroRN" in cm2.loaded, "NS を変えた後はアンロードに戻し、ロード指定は読み込む"
    print("open with changes (strict Maya): OK")

    # ── 画面 ──
    d = tmpdir()
    p = os.path.join(d, "shot.ma")
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(MA)
    sent = []
    from ui.reference_editor import ReferenceEditor
    import ui.reference_editor as re_mod
    re_mod.QMessageBox.question = staticmethod(lambda *a, **k: re_mod.QMessageBox.Yes)
    ed = ReferenceEditor(ma_file_path=p, run_open=lambda code, label, path: sent.append((label, path)))
    ed.show()
    assert ed._table.rowCount() == 3
    assert not ed._apply_btn.isEnabled() and not hasattr(ed, "_save_btn") and not hasattr(ed, "_del_btn")
    # 2026-12-18: 打った時点で一覧に当たる（«変更を保存» は無い）
    ed._table.selectRow(0)
    ed._ns_edit.setText("heroB")
    ed._ns_edit.textEdited.emit("heroB")
    assert ed._ops[0]["namespace"] == "heroB" and ed._apply_btn.isEnabled()
    assert ed._table.item(0, 1).text() == "heroB", "一覧の表示もその場で変わる"
    assert ed._reset_btn.isEnabled()
    ed._reset_btn.click()
    assert ed._ops[0]["namespace"] == "hero" and not ed._apply_btn.isEnabled() and not ed._reset_btn.isEnabled(), "リセットでファイルの状態に戻る"
    # ロード列の 🗑 で削除の印、もう一度で取り消し、リセットでも戻る
    w1 = ed._table.cellWidget(1, 0)
    w1._trash.click()
    for _ in range(5):
        app.processEvents()
    assert ed._ops[1]["delete"] and "1" in ed._pending_label.text()
    ed._table.selectRow(0)
    ed._reset_btn.click()
    assert not ed._ops[1]["delete"], "選んでいない行も含め、リセットで削除の印も外れる"
    ed._table.cellWidget(1, 0)._trash.click()
    # ロードのチェックもその場で当たる
    ed._table.cellWidget(0, 0)._cb.setChecked(False)
    for _ in range(5):
        app.processEvents()
    assert ed._ops[0]["loaded"] is False and ed._ops[1]["delete"]
    ed._table.cellWidget(0, 0)._cb.setChecked(True)
    for _ in range(5):
        app.processEvents()
    ed._open(close=False)
    assert sent and sent[-1][1] == p
    assert [b.text() for b in (ed._open_btn, ed._open_close_btn, ed._close_btn)] in (["開く", "開いて閉じる", "閉じる"], ["Open", "Open and close", "Close"])
    assert ed._apply_btn.text() in ("上書き保存", "Save to file")
    with open(p, encoding="utf-8") as f:
        assert f.read() == MA, "開くだけではファイルを書き換えない"
    ed._apply_to_file()
    with open(p, encoding="utf-8") as f:
        assert "bagRN" not in f.read()
    assert os.path.isfile(p + ".mfm_bak")
    assert ed._table.rowCount() == 2 and not ed._apply_btn.isEnabled()
    ed._discard_ok = True
    ed.close()
    print("editor: OK")
    finish(True)


run(step, delay=500)
