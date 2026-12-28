# -*- coding: utf-8 -*-
"""シーンクリーンアップ（プラグイン以外の項目。ユーザー指示 2026-12-04）。

実際のシーンで原因を確かめた 3 つの «よく出る警告» を、開く前にファイルから直せること。
  usd       UsdDefaultSettings（A: 消す ／ B: mayaUsd の requires を足す）
  techenum  参照編集に残った dx11Shader の techniqueEnum の addAttr（グループの件数も直す）
  locknode  参照先の «select -ne :共有ノード» の直後の «lockNode -l 0 -lu 1;»
  fps       参照先とフレームレートが違う（情報のみ）
"""
import io
import os
import re

from _common import *  # noqa: F401,F403
from _common import app, sm, tmpdir, finish
from core import scene_cleanup as sc
from core import cleanup_rules as cr
from core.compat import QLabel, QCheckBox
from core.compat import QtWidgets as _QtW

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


REF = (
    '//Maya ASCII 2027 scene\n'
    'requires maya "2027";\n'
    'currentUnit -l centimeter -a degree -t film;\n'
    'createNode transform -n "cam";\n'
    'select -ne :initialShadingGroup;\n'
    '\tsetAttr -k on ".ro" yes;\n'
    'lockNode -l 0 -lu 1;\n'
    'select -ne :initialParticleSE;\n'
    '\tsetAttr -k on ".ro" yes;\n'
    'lockNode -l 0 -lu 1;\n'
    'select -ne :defaultRenderGlobals;\n'
    '\tsetAttr ".ren" -type "string" "arnold";\n'
    'createNode transform -n "own";\n'
    'lockNode -l 0 -lu 1;\n'
)

SHOT = (
    '//Maya ASCII 2027 scene\n'
    'file -rdi 1 -ns "cam" -rfn "camRN" -typ "mayaAscii" "%(ref)s";\n'
    'file -r -ns "cam" -dr 1 -rfn "camRN" -typ "mayaAscii" "%(ref)s";\n'
    'requires maya "2027";\n'
    'currentUnit -l centimeter -a degree -t ntsc;\n'
    'createNode reference -n "chrRN";\n'
    '\tsetAttr ".ed" -type "dataReferenceEdits" \n'
    '\t\t"chrRN"\n'
    '\t\t"chrRN" 4\n'
    '\t\t1 "chr:matA" "techniqueEnum" "te" " -e -s 0 -is 1 -ci 1 -k 1 -nn \\"Technique\\" -min 0 -max 2 -en \\"A:B:C\\" -at \\"enum\\""\n'
    '\t\t\n'
    '\t\t2 "chr:matA" "techniqueEnum" " 1"\n'
    '\t\t1 "chr:matB" "techniqueEnum" "te" " -e -s 0 -is 1 -ci 1 -k 1 -nn \\"Technique\\" -min 0 -max 2 -en \\"A:B:C\\" -at \\"enum\\""\n'
    '\t\t\n'
    '\t\t1 "chr:ctl" "myAttr" "ma" " -ci 1 -at \\"double\\""\n'
    '\t\t"chrRN" 1\n'
    '\t\t1 "chr:matC" "techniqueEnum" "te" " -e -s 0 -en \\"A:B\\" -at \\"enum\\""\n'
    '\t\t"chrRN.placeHolderList[1]" "";\n'
    'createNode transform -n "keepMe";\n'
    'createNode UsdDefaultSettings -n "UsdDefaultRenderSettings";\n'
    '\trename -uid "1F6CDE44";\n'
    '\tsetAttr ".ssl" -type "string" "#usda 1.0\\n\\n";\n'
    'lockNode -l 1 ;\n'
    'createNode transform -n "after";\n'
)


def groups(text):
    out, cur = [], None
    for ln in text.splitlines():
        m = re.match(r'^\t+"([^"]*)" (\d+)$', ln)
        if m:
            cur = [m.group(1), int(m.group(2)), 0]
            out.append(cur)
        elif cur and re.match(r"^\t+\d+ ", ln):
            cur[2] += 1
    return out


d = tmpdir()
ref = os.path.join(d, "cam_default.ma").replace("\\", "/")
shot = os.path.join(d, "shot.ma").replace("\\", "/")
io.open(ref, "w", encoding="utf-8", newline="\n").write(REF)
io.open(shot, "w", encoding="utf-8", newline="\n").write(SHOT % {"ref": ref})

# ── 1) 点検 ──
s_ref = sc.scan_ma(ref, is_ref=True)
check(s_ref["locknode"] == 2 and s_ref["unit"] == "film",
      "参照先: 共有ノードの直後の lockNode だけ 2 件（自分のノードの分は数えない）（%r）" % s_ref)
s_shot = sc.scan_ma(shot)
check(s_shot["usd"] and s_shot["techenum"] == 3 and s_shot["unit"] == "ntsc",
      "開くファイル: USD の設定ノードと techniqueEnum の addAttr 3 件（%r）" % s_shot)
info = sc.check(shot, {"mtoa", "mayausdplugin"})
def _n(p):
    return os.path.normcase(os.path.normpath(p))


ex = {_n(k): v for k, v in ((info or {}).get("extras") or {}).items()}
check(info is not None and info["top"] == [] and set(ex) == {_n(shot), _n(ref)}
      and ex[_n(ref)].get("fps_diff") and info["usd_available"],
      "無いプラグインが無くても、その他の項目があれば一覧を出す（%r）" % (info and info.get("extras")))

# 拡張子付きの requires（Maya 同梱の renderSetup.py 等）は «無い» にしない（実機 2026-12-05）
rs = os.path.join(d, "rs.ma").replace("\\", "/")
io.open(rs, "w", encoding="utf-8", newline="\n").write(
    '//Maya ASCII 2027 scene\nrequires maya "2027";\nrequires "renderSetup.py" "1.0";\n'
    'requires "realOld" "1.0";\ncreateNode transform -n "x";\n')
from core import stale_plugins as _sp
r_rs = _sp.check(rs, {"rendersetup"})
check(r_rs is not None and r_rs["top"] == ["realOld"],
      "拡張子付きの renderSetup.py は使えるプラグインと照合する（%r）" % (r_rs and r_rs["top"]))
check(_sp.plugin_key("renderSetup.py") == _sp.plugin_key("renderSetup") == "rendersetup"
      and _sp.plugin_key("mtoa.mll") == "mtoa", "拡張子を外して比べる")

# ── 2) 書き換え ──
import shutil
a = shot + ".a.ma"
shutil.copy(shot, a)
r = sc.apply(a, {"usd": "remove", "techenum": True})
t = io.open(a, encoding="utf-8").read()
check(r["usd"] == 1 and "UsdDefaultSettings" not in t and "lockNode -l 1" not in t
      and 'createNode transform -n "after";' in t and 'createNode transform -n "keepMe";' in t,
      "A: USD の設定ノードの塊（直後の lockNode -l 1 も）だけを消す")
check(r["techenum"] == 3 and '"te" " -e' not in t and '"myAttr"' in t and '"techniqueEnum" " 1"' in t,
      "techniqueEnum の addAttr だけを消し、値の編集（種類 2）と他の addAttr は残す")
g = groups(t)
check(g == [["chrRN", 2, 2], ["chrRN", 0, 0]], "参照編集のグループの件数を直す（%r）" % g)
# r167: 名前が長いと Maya は 1 件を 2 行（ノード名の後でも）に分けて書く。取りこぼさない
w = shot + ".w.ma"
WRAP = (SHOT % {"ref": ref}).replace('"chr:matA" "techniqueEnum" "te" " -e', '"chr:matA" "techniqueEnum" "te" \n\t\t" -e') \
    .replace('"chr:matB" "techniqueEnum" "te" " -e', '"chr:matB" \n\t\t"techniqueEnum" "te" " -e')
io.open(w, "w", encoding="utf-8", newline="\n").write(WRAP)
check(sc.scan_ma(w)["techenum"] == 3, "2 行に分かれた techniqueEnum も数える（%r）" % sc.scan_ma(w))
r = sc.apply(w, {"usd": "remove", "techenum": True})
tw = io.open(w, encoding="utf-8").read()
check(r["techenum"] == 3 and tw == t, "2 行に分かれていても、1 行の時とまったく同じ結果になる")
b = shot + ".b.ma"
shutil.copy(shot, b)
r = sc.apply(b, {"usd": "require", "plugins": []})
t = io.open(b, encoding="utf-8").read()
check(r["usd"] == 1 and 'requires "mayaUsdPlugin"' in t and "UsdDefaultSettings" in t
      and t.index('requires "mayaUsdPlugin"') > t.index('requires maya "2027"'),
      "B: mayaUsd の requires を足す（ノードは残す）")
check(sc.scan_ma(b)["usd"] is False, "B の後は USD の項目が出ない")
c = ref + ".c.ma"
shutil.copy(ref, c)
r = sc.apply(c, {"locknode": True})
t = io.open(c, encoding="utf-8").read()
check(r["locknode"] == 2 and t.count("lockNode -l 0 -lu 1;") == 1,
      "参照先の共有ノードの直後の lockNode だけを消す（自分のノードの分は残す）")

# ── 3) 一覧（カテゴリ別）──
from ui import stale_plugin_dialog as spd
rules = {"__cleanup__": {"techenum": "remove"}}
dlg = spd.StalePluginDialog(info, "open", rules=rules, preset="MM")
check(dlg.windowTitle().endswith(("シーンクリーンアップ", "Scene cleanup")), "窓の名前は «シーンクリーンアップ»")
labels = [w.text() for w in dlg.findChildren(QLabel)]
check(("その他の整理" in labels or "Other cleanup" in labels), "カテゴリ «その他の整理» がある")
usd = dlg.extra("usd", shot)
check(usd is not None and usd.currentData() == "keep" and usd.findData("require") >= 0,
      "USD: 未判別は «何もしない»、A／B を選べる")
te = dlg.extra("techenum", shot)
check(isinstance(te, QCheckBox) and te.isChecked(), "登録済み（消す）は ON で出る")
lk = dlg.extra("locknode", ref)
check(lk is not None and not lk.isEnabled(), "参照先の項目は «参照先も修正» が OFF の間は変えられない")
usd.setCurrentIndex(usd.findData("remove"))
ops = dict(dlg.plan_ops())
ops = {_n(k): v for k, v in ops.items()}
check(ops.get(_n(shot), {}).get("usd") == "remove" and ops[_n(shot)].get("techenum") and _n(ref) not in ops,
      "直す内容に USD・techniqueEnum が入る。参照先は OFF なので入らない（%r）" % ops)
dlg.refs_cb.setChecked(True)
lk.setChecked(True)
order = [os.path.basename(f) for f, _o in dlg.plan_ops()]
check(order == ["cam_default.ma", "shot.ma"], "参照先を先に、開くファイルを最後に（%r）" % order)
new, changed = dlg.registration_cleanup()
check(new == {"usd": "remove", "locknode": "remove"} and changed == {},
      "未判別の決定を返す（%r / %r）" % (new, changed))
dlg._run()
check(dlg.choice == spd.RUN, "その他の項目だけでも «実行» で直す")
rd = spd.StaleRegisterDialog("MM", [(cr.item_title("usd"), None, "remove", "usd")])
check(rd.row_texts[0][1:] in (("未判別", "A: ノードを消す"), ("Undecided", "A: Delete node")),
      "保存の確認に USD の選び方を出す（%r）" % (rd.row_texts,))
rd.close()

# ── 4) 設定（シーンクリーンアップのタブ。カテゴリ別）──
sm.save_stale_rules("default", cr.with_cleanup({"fooplug": {"name": "fooPlug", "remove": True}},
                                               {"usd": "require"}))
from ui.quick_nav_editor import QuickNavPresetEditor
ed = QuickNavPresetEditor(sm)
ed._load_stale_for("default")
tabs = [ed._tabs.tabText(i) for i in range(ed._tabs.count())]
check("シーンクリーンアップ" in tabs or "Scene cleanup" in tabs, "設定のタブ名は «シーンクリーンアップ»（%r）" % tabs)
check(ed._cleanup_combos["usd"].currentData() == "require" and ed._cleanup_combos["techenum"].currentData() is None,
      "USD の選び方がプリセットに入っていて、設定で見られる")
check([r.property("stale_key") for r in ed._stale_rows] == ["fooplug"], "プラグインの欄に __cleanup__ を出さない")
ed._cleanup_combos["techenum"].setCurrentIndex(ed._cleanup_combos["techenum"].findData("keep"))
got = ed._collect_stale()
check(cr.cleanup_rules(got) == {"usd": "require", "techenum": "keep"} and "fooplug" in got,
      "設定で変えた選び方を保存する（%r）" % got)
ed.close()
sm.save_stale_rules("default", {})
finish(not fails)
