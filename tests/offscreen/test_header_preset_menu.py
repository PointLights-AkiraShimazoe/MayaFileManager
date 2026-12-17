# -*- coding: utf-8 -*-
"""2026-12-16: リファレンスプリセットをヘッダーから実行・プリセットエディタの «シーンから» 取り込み。

* クリック動作の左隣のボタン → プルダウン（切り離せる）。一番上に歯車でエディタ、
  プリセットごとに «新規シーンに実行» «既存シーンに実行»
* 新規シーンは Maya の «保存しますか？»（saveChanges）を通してから
* プリセットエディタの最小サイズは小さく、«シーンから» で接続中の Maya か .ma から取り込む"""
import os
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run
from core.settings_manager import SettingsManager
from ui.main_window import MainWindow
import ui.main_window as mw_mod

sm = SettingsManager()
sm.save_reference_presets({"Shot_Layout": {"references": [{"namespace": "hero", "path": "D:/a/Hero.mb", "enabled": True}]},
                           "Char": {"references": []}})
w = MainWindow(settings_manager=sm)
sent = []
w._maya_send_or_prompt = lambda code, label, log=None: sent.append((code, label, log)) or True


def step():
    blk = w._action_blk
    g = blk.layout()
    assert g.itemAtPosition(0, 0).widget() is blk.preset_btn, "クリック動作の左隣"
    assert g.itemAtPosition(0, 1).widget() is blk.click_icon
    m = blk.preset_menu
    assert m.isTearOffEnabled(), "切り離せる"
    w._rebuild_preset_menu()
    acts = [a for a in m.actions() if a.text()]
    assert "エディタ" in acts[0].text() or "Editor" in acts[0].text(), acts[0].text()
    names = [a.text() for a in acts[1:]]
    assert names == ["Char", "Shot_Layout"], names
    sub = acts[2].menu()
    subs = [a.text() for a in sub.actions()]
    assert len(subs) == 2, subs
    sub.actions()[0].trigger()                        # 新規シーンに実行
    code, label, log = sent[-1]
    assert "saveChanges" in code and "file -force -new" in code and "hero" in code and "\n" not in code, code[:200]
    sub.actions()[1].trigger()                        # 既存シーンに実行
    assert "saveChanges" not in sent[-1][0]
    print("header preset menu: OK")

    # エディタ
    from ui.preset_editor import ReferencePresetEditor
    import ui.preset_editor as pe_mod
    d = tmpdir()
    ma = os.path.join(d, "s.ma")
    with open(ma, "w", encoding="utf-8") as f:
        f.write('file -rdi 1 -ns "cam" -rfn "camRN" -typ "mayaAscii" "D:/a/cam.ma";\n'
                'file -r -ns "cam" -dr 1 -rfn "camRN" -typ "mayaAscii" "D:/a/cam.ma";\n')
    pe_mod.pick_open_file = lambda *a, **k: (ma, "")
    ed = ReferencePresetEditor(sm, parent=None, bridge_cb=lambda: None)
    assert ed.minimumWidth() <= 460 and ed.minimumHeight() <= 320, (ed.minimumWidth(), ed.minimumHeight())
    changed = []
    ed.presets_changed.connect(lambda: changed.append(1))
    for i in range(ed._preset_list.count()):
        if ed._preset_list.item(i).text() == "Shot_Layout":
            ed._preset_list.setCurrentRow(i)
    ed._import_from_scene()
    got = [x["namespace"] for x in ed._collect_preset().get("references", [])]
    assert got == ["hero", "cam"], got
    ed._import_from_scene()                            # 同じものは二重に入れない
    assert [x["namespace"] for x in ed._collect_preset().get("references", [])] == ["hero", "cam"]
    ed._save_preset()
    assert changed, "保存でヘッダーのプルダウンを作り直す合図"
    ed.close()
    print("preset editor from scene: OK")
    finish(True)


run(step, delay=1500)
