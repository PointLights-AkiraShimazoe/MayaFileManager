# -*- coding: utf-8 -*-
"""r157（島添さん指示 2026-11-28）:
「FBX の書き出し時ですが、接続されている maya の FBX のプリセットを呼び出し、
  その設定で書き出せる様にしてください」

確かめること:
  1) 接続中の Maya に聞くコードが、Maya の FBX 書き出し画面と同じ場所のプリセットを返す
     （<MAYA_APP_DIR>/FBX/Presets/<FBX の版>/export と、Maya 付属の FBX/Presets/export。
       .fbxexportpreset だけ。ゲーム用・DAE 用は出さない）
  2) プリセットを選ぶと、書き出しはそのプリセットを読み込んで行い、個別の設定は送らない。
     選ばなければ今までどおり
  3) 保存ダイアログ: Maya の FBX の時だけ «プリセット» が出る。読み込み中・取れない時の表示。
     選ぶと個別の設定は灰色。前回のプリセットを覚える（Maya の版が変わっても名前で選び直す）
  4) Windows: 本物の Maya でプリセットを読み込んで書き出せる（上方向がプリセットどおりになる）
"""
import io
import json
import os
import subprocess
import sys
import types
from _common import *  # noqa: F401,F403
from _common import tmpdir, finish

from core import dcc_save as ds

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


d = tmpdir("mfm_fbxpre_")
ua = os.path.join(d, "maya_app")
udir = os.path.join(ua, "FBX", "Presets", "2020.3.9", "export")
os.makedirs(udir)
plug = os.path.join(d, "plug-ins")
mdir = os.path.join(plug, "FBX", "Presets", "export")
os.makedirs(mdir)
for n in ("MM_CharaAnim.fbxexportpreset", "User defined.fbxexportpreset", "old.daeexportpreset"):
    io.open(os.path.join(udir, n), "w").write("x")
for n in ("Autodesk MotionBuilder.fbxexportpreset", "Autodesk_ME_ModelGame.gamefbxexportpreset"):
    io.open(os.path.join(mdir, n), "w").write("x")
os.makedirs(os.path.join(ua, "FBX", "Presets", "2019.5", "export"))
io.open(os.path.join(ua, "FBX", "Presets", "2019.5", "export", "old_ver.fbxexportpreset"), "w").write("x")

# 1) 聞くコード（maya.cmds を差し替えて実行）
fake = types.ModuleType("maya.cmds")
fake.loadPlugin = lambda *a, **k: None
fake.pluginInfo = lambda name, q=True, version=False, path=False: (
    "2020.3.9" if version else os.path.join(plug, "fbxmaya.mll").replace("\\", "/"))
fake.internalVar = lambda userAppDir=False: ua.replace("\\", "/") + "/"
mpkg = types.ModuleType("maya")
mpkg.cmds = fake
_saved = {k: sys.modules.get(k) for k in ("maya", "maya.cmds")}
sys.modules["maya"], sys.modules["maya.cmds"] = mpkg, fake
try:
    reply = eval(ds.fbx_presets_code(), {})
finally:
    for k, v in _saved.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
got = ds.parse_fbx_presets(reply)
names = [(n, s) for n, _p, s in (got or [])]
check(names == [("MM_CharaAnim", "user"), ("User defined", "user"), ("Autodesk MotionBuilder", "maya")],
      "接続中の Maya のプリセット（ユーザー＋Maya 付属・今の FBX の版だけ・.fbxexportpreset だけ）（%r）" % (names,))
check(got and all(os.path.isfile(p) for _n, p, _s in got), "返るパスは実在するファイル")
check(ds.parse_fbx_presets("garbage") is None and ds.parse_fbx_presets(None) is None, "読めない応答は None")

# 2) 書き出しのコード
pre = got[0][1] if got else "C:/x.fbxexportpreset"
c_pre = ds.maya_code("D:/out/a.fbx", "export", dict(ds.defaults_for("maya", ".fbx"), preset=pre))
c_raw = ds.maya_code("D:/out/a.fbx", "export", ds.defaults_for("maya", ".fbx"))
compile(c_pre, "pre", "eval")
check("FBXLoadExportPresetFile" in c_pre and pre.replace("\\", "/") in c_pre and "FBXExportUpAxis" not in c_pre
      and "FBXExport -f" in c_pre and "-s" in c_pre,
      "プリセットを選ぶと、そのプリセットを読み込んで書き出す（個別の設定は送らない）")
check("FBXLoadExportPresetFile" not in c_raw and "FBXExportUpAxis" in c_raw, "選ばなければ今までどおり個別の設定で書き出す")
check("プリセットが見つかりません" in c_pre, "プリセットが消えていたら書き出さずに知らせる")

# 3) 保存ダイアログ
from core.compat import QComboBox
from ui.save_dialog import SaveDialog


class SM:
    def __init__(self):
        self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, k, v, save=False):
        self.d[k] = v

    def resolve_auto_name_rule(self, folder):
        return None, {}, ""


sm = SM()
out_dir = tmpdir("mfm_fbxpre_out_")
dlg = SaveDialog("maya", "export", out_dir, "chr_A.fbx", sm)
cb = dlg.findChild(QComboBox, "fbxPreset")
check(cb is not None and cb.count() == 2 and not cb.model().item(1).isEnabled(), "開いた直後は «読み込み中…»")
dlg.set_fbx_presets(got)
cb = dlg._fbx_combo          # 作り直した方（前の物は deleteLater 待ち）
check(cb is not None and cb.count() == 4, "プリセットが並ぶ（なし＋3 件）（%d）" % (cb.count() if cb else -1))
others = [w for k, w in dlg._opt_widgets.items()]
check(all(w.isEnabled() for w in others), "«なし» の間は個別の設定を触れる")
cb.setCurrentIndex(1)
check(all(not w.isEnabled() for w in others), "プリセットを選ぶと個別の設定は灰色")
check(dlg.current_options().get("preset") == got[0][1], "選んだプリセットのパスが書き出しに渡る")
dlg._on_accept()
check("FBXLoadExportPresetFile" in dlg.dcc_code(), "ダイアログから作るコードもプリセットを使う")
# 前回のプリセットを覚える。Maya の版が変わって場所が違っても、名前で選び直す
moved = [(n, p.replace("2020.3.9", "2021.0.1"), s) for n, p, s in got]
dlg2 = SaveDialog("maya", "export", out_dir, "chr_B.fbx", sm)
dlg2.set_fbx_presets(moved)
cb2 = dlg2._fbx_combo
check(cb2 is not None and cb2.currentText() == "MM_CharaAnim", "前回のプリセットを名前で選び直す（%r）" % (cb2.currentText() if cb2 else None,))
dlg3 = SaveDialog("maya", "export", out_dir, "chr_C.fbx", SM())
dlg3.set_fbx_presets(None)
cb3 = dlg3._fbx_combo
check(cb3 is not None and cb3.count() == 1 and "Maya" in cb3.toolTip(), "Maya から取れない時は «なし» だけで、理由をマウスオーバーで出す")
dlg4 = SaveDialog("maya", "export", out_dir, "chr_D.ma", SM())
check(dlg4.findChild(QComboBox, "fbxPreset") is None, "FBX 以外ではプリセットを出さない")
dlg5 = SaveDialog("blender", "export", out_dir, "chr_E.fbx", SM())
check(dlg5.findChild(QComboBox, "fbxPreset") is None, "Blender ではプリセットを出さない")

# 4) 本物の Maya
if os.name == "nt":
    md = tmpdir("mfm_fbxpre_maya_")
    preset = os.path.join(md, "zup.fbxexportpreset")
    # 上方向 Z のプリセットは、Maya 付属のプリセットを写して上方向だけ変えて作る
    script = os.path.join(md, "run.py")
    io.open(script, "w", encoding="utf-8").write(r'''
import os, sys, json
import maya.standalone
maya.standalone.initialize(name="python")
import maya.cmds as cmds, maya.mel as mel
md, code_pre, out = sys.argv[1:4]
cmds.loadPlugin("fbxmaya", quiet=True)
pre = os.path.join(md, "zup.fbxexportpreset").replace(chr(92), "/")
import re
# Maya 付属のプリセットを写し、上方向だけ Z に変えたものを用意する
_bd = os.path.join(os.path.dirname(cmds.pluginInfo("fbxmaya", q=True, path=True)), "FBX", "Presets", "export")
_src = open(os.path.join(_bd, "Autodesk Media and Entertainment.fbxexportpreset"), encoding="utf-8", errors="replace").read()
_z = re.sub(r'(<UpAxis\b[^>]*?)enumSelected="[YZ]"([^>]*?)\bv="\d"', r'\1enumSelected="Z"\2v="1"', _src, count=1)
open(pre, "w", encoding="utf-8").write(_z)
mel.eval("FBXResetExport")
cmds.select(cmds.polyCube()[0])
cmds.confirmDialog = lambda *a, **k: None
res = {"preset_written": os.path.isfile(pre)}
r = eval(open(code_pre, encoding="utf-8").read(), {})
res["reply"] = str(r)
res["up_after"] = mel.eval("FBXExportUpAxis -q")
fbx = os.path.join(md, "out.fbx")
res["fbx"] = os.path.getsize(fbx) if os.path.isfile(fbx) else -1
res["list_reply"] = str(eval(open(os.path.join(md, "list.txt"), encoding="utf-8").read(), {}))
json.dump(res, open(out, "w"))
maya.standalone.uninitialize()
''')
    fbx = os.path.join(md, "out.fbx").replace("\\", "/")
    cpath = os.path.join(md, "code.txt")
    io.open(cpath, "w", encoding="utf-8").write(
        ds.maya_code(fbx, "export", dict(ds.defaults_for("maya", ".fbx"), preset=preset.replace("\\", "/"))))
    io.open(os.path.join(md, "list.txt"), "w", encoding="utf-8").write(ds.fbx_presets_code())
    outj = os.path.join(md, "out.json")
    r = subprocess.run([sys.executable, script, md, cpath, outj], capture_output=True, text=True, timeout=300)
    res = json.load(io.open(outj)) if os.path.isfile(outj) else {}
    if not res:
        print(r.stdout[-1500:], r.stderr[-2000:], flush=True)
    check(res.get("preset_written"), "本物の Maya: プリセットを用意できた")
    check(res.get("fbx", -1) > 0 and str(res.get("reply", "")).startswith("saved:"),
          "本物の Maya: プリセットで書き出せる（%r）" % (res,))
    lst = ds.parse_fbx_presets(res.get("list_reply")) or []
    check(any(n == "Autodesk MotionBuilder" and src == "maya" for n, _p, src in lst),
          "本物の Maya: Maya 付属のプリセットが一覧に出る（%r）" % ([(n, src) for n, _p, src in lst],))
    check(res.get("up_after") == "z", "本物の Maya: 書き出しの設定がプリセットどおり（上方向 Z）（%r）" % (res.get("up_after"),))

finish(not fails)
if fails:
    print("FAILED:", fails)
