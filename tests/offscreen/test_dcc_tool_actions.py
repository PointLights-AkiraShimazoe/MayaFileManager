# -*- coding: utf-8 -*-
"""2026-12-16: 接続中の Maya に入っているツールで増える右クリック（core/dcc_tool_actions）と、
設定 › 右クリック の «ユーザー» メニュー（core/user_menus）。

新しいツールの項目を足したら EXPECT に 1 行足す（id: (拡張子, Maya 側に有る時に評価が真になる偽モジュール)）。"""
import os
import sys
import types
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run
import ui.browser_panel as bp
from core import dcc_tool_actions as dta, user_menus as um

_MG = lambda **attrs: {"mgear": {}, "mgear.shifter": {}, "mgear.shifter.io": attrs}
EXPECT = {
    # id: (対象の拡張子（右クリックに出ないものは None）, {偽のモジュール名: {属性: 値}})
    "mgear_build_from_template": (".sgt", _MG(build_from_file=lambda **k: None)),
    "mgear_import_template": (".sgt", _MG(import_guide_template=lambda *a, **k: None)),
    "mgear_export_template": (None, _MG(export_guide_template=lambda **k: None)),
    "mgear_export_template_overwrite": (".sgt", _MG(export_guide_template=lambda **k: None)),
}


def _fake_modules(spec):
    made = []
    for name, attrs in spec.items():
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        made.append(name)
    for name in made:                      # 親に子を付ける（fromlist の import 用）
        if "." in name:
            parent, child = name.rsplit(".", 1)
            setattr(sys.modules[parent], child, sys.modules[name])
    return made


def _eval_maya_code(code):
    """Maya の commandPort と同じく «1 つの式» として評価する。"""
    assert "\n" not in code, "commandPort へ送るのは 1 行の式"
    return eval(code, {})


def step():
    ids = [a["id"] for a in dta.ACTIONS]
    assert sorted(ids) == sorted(EXPECT), ("EXPECT に足すこと", ids)
    assert len(set(ids)) == len(ids)
    # 無い Maya: すべて偽
    got = dta.parse_probe(_eval_maya_code(dta.probe_code()))
    assert got == {i: False for i in ids}, got
    # 有る Maya: 真
    for i, (ext, mods) in EXPECT.items():
        made = _fake_modules(mods)
        got = dta.parse_probe(_eval_maya_code(dta.probe_code()))
        assert got.get(i) is True, (i, got)
        for m in made:
            sys.modules.pop(m, None)
    print("probe: feature detection OK")
    # 対象の拡張子・単一選択
    avail = {i: True for i in ids}
    assert [a["id"] for a in dta.matching(["D:/w/a.sgt"], avail)] == ["mgear_build_from_template", "mgear_import_template", "mgear_export_template_overwrite"]
    assert [e for e, _a in dta.export_exts(avail)] == [".sgt"] and dta.export_exts({}) == []
    assert dta.matching(["D:/w/a.sgt", "D:/w/b.sgt"], avail) == []          # single
    assert dta.matching(["D:/w/a.ma"], avail) == []
    assert dta.matching(["D:/w/a.sgt"], {}) == []
    # 実行コード: 1 行・パスが入る・Maya 側で build_from_file(filePath=…) を呼ぶ
    called = {}
    made = _fake_modules({"mgear": {}, "mgear.shifter": {},
                          "mgear.shifter.io": {"build_from_file": lambda **k: called.update(k)}})
    code = dta.run_code(dta.ACTIONS[0], ["D:/Work/リグ/hero.sgt"])
    _eval_maya_code(code)
    assert called == {"filePath": "D:/Work/リグ/hero.sgt"}, called
    for m in made:
        sys.modules.pop(m, None)
    # インポート・書き出し
    got = {}
    made = _fake_modules(_MG(import_guide_template=lambda p, **k: got.update(imp=p),
                             export_guide_template=lambda **k: got.update(exp=k.get("filePath"))))
    sys.modules["maya"] = types.ModuleType("maya")
    cm = types.ModuleType("maya.cmds")
    cm.ls = lambda **k: ["guide"]
    sys.modules["maya.cmds"] = cm
    sys.modules["maya"].cmds = cm
    _eval_maya_code(dta.run_code(dta.ACTIONS[1], ["D:/w/t.sgt"]))
    from ui.save_dialog import SaveDialog
    sd = SaveDialog("maya", "export", tmpdir(), "rig.sgt", sm=None, extra_exts=[".sgt"])
    assert sd._ext_combo.findData(".sgt") >= 0, "選択を保存で .sgt を選べる"
    sd._result_path = "D:/w/rig.sgt"
    _eval_maya_code(sd.dcc_code())
    assert got == {"imp": "D:/w/t.sgt", "exp": "D:/w/rig.sgt"}, got
    sd2 = SaveDialog("maya", "save", tmpdir(), "", sm=None, extra_exts=[".sgt"])
    assert sd2._ext_combo.findData(".sgt") < 0, "シーンの保存には出さない"
    sd3 = SaveDialog("maya", "export", tmpdir(), "", sm=None)
    assert sd3._ext_combo.findData(".sgt") < 0, "mGear の無い Maya では出さない"
    for m in made + ["maya", "maya.cmds"]:
        sys.modules.pop(m, None)
    print("run code: OK")

    # ── ユーザー ──
    assert um.normalize_exts(".SGT, ma;.mb  *") == [".sgt", ".ma", ".mb", "*"]
    items = [{"name": "Print", "exts": [".sgt"], "target": "manager", "script": "OUT.append((PATH, list(PATHS)))"},
             {"name": "All", "exts": ["*"], "target": "maya", "script": "print(PATH)"},
             {"name": "", "exts": [".sgt"], "target": "maya", "script": "x"}]
    from core.settings_manager import SettingsManager
    sm = SettingsManager()
    um.save(sm, items)
    loaded = um.load(sm)
    assert [i["name"] for i in loaded] == ["Print", "All"], loaded         # 名前なしは捨てる
    assert [i["name"] for i in um.matching(loaded, ["D:/a.sgt"])] == ["Print", "All"]
    assert [i["name"] for i in um.matching(loaded, ["D:/a.ma"])] == ["All"]
    import builtins
    builtins.OUT = []
    try:
        assert um.run_local(loaded[0], ["D:/a.sgt", "D:/b.sgt"]) is None
        assert builtins.OUT == [("D:/a.sgt", ["D:/a.sgt", "D:/b.sgt"])], builtins.OUT
    finally:
        del builtins.OUT
    err = um.run_local({"name": "bad", "script": "raise ValueError('boom')"}, ["D:/a"])
    assert err and "boom" in err
    ns = {"RESULT": []}
    item = dict(loaded[1], script="RESULT.append(PATH)")
    code = um.maya_code(item, ["D:/x.ma"])
    assert "\n" not in code
    eval(code.replace("({})", "(ns)"), {"ns": ns})
    assert ns["RESULT"] == ["D:/x.ma"], ns["RESULT"]
    from core.settings_share import SHARE_KEYS
    assert um.KEY in SHARE_KEYS                                                  # チームへ配れる
    print("user menus: OK")

    # ── 右クリックに出る ──
    b = make_panel()
    d = tmpdir()
    for n in ("hero.sgt", "scene.ma"):
        open(os.path.join(d, n), "w").close()
    b.navigate_to(d)
    b._dcc_callback = lambda *a: None
    b.set_dcc_target_provider(lambda: "maya")
    ran = []
    b.set_extra_menu_provider(lambda ps: {
        "tools": [("mGear: X", lambda: ran.append("tool"), "tip")] if ps[0].endswith(".sgt") else [],
        "user": [("Print", lambda: ran.append("user"), "Manager")]})
    cap = []

    class _Menu(bp.QMenu):
        def exec_(self, *a, **k):
            top = []
            for x in self.actions():
                if x.menu() is not None:
                    top.append((x.text(), [y.text() for y in x.menu().actions()]))
                elif x.text():
                    top.append(x.text())
            cap.append((top, self))
        exec = exec_
    bp.QMenu = _Menu
    b._popup_context_menu([os.path.join(d, "hero.sgt")], b.mapToGlobal(b.rect().center()))
    top, menu = cap[-1]
    assert "mGear: X" in top, top
    assert ("ユーザー", ["Print"]) in top or ("User", ["Print"]) in top, top
    for x in menu.actions():
        if x.text() == "mGear: X":
            x.trigger()
        if x.menu() is not None and x.text() in ("ユーザー", "User"):
            x.menu().actions()[0].trigger()
    assert ran == ["tool", "user"], ran
    b._popup_context_menu([os.path.join(d, "scene.ma")], b.mapToGlobal(b.rect().center()))
    assert "mGear: X" not in cap[-1][0]
    print("context menu: OK")

    # ── 設定のタブ ──
    from ui.settings_dialog import SettingsDialog
    dlg = SettingsDialog(sm)
    tab = dlg._user_menu_tab
    assert [i["name"] for i in tab.get_items()] == ["Print", "All"]
    tab._add()
    tab._name.setText("New"); tab._store()
    tab._exts.setText("fbx .OBJ"); tab._store()
    dlg._apply()
    assert [(i["name"], i["exts"]) for i in um.load(sm)][-1] == ("New", [".fbx", ".obj"]), um.load(sm)
    dlg.close()
    print("settings tab: OK")
    finish(True)


run(step)
