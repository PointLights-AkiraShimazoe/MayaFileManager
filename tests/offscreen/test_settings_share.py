# -*- coding: utf-8 -*-
"""r147: 設定の書き出し／読み込み（チームへの配布）とプロファイル。

ユーザー指示 2026-11-30（仕様の要点）:
- ファイルメニューから書き出し。メインか、プリセット（複数可）を選べる
- 読み込み: メインはプロファイルを複数持て、default がある。別名で保存か、
  任意のプロファイルへ上書き
- プリセットは «左に読み込むプリセット名、右に入力もできるプルダウン»。
  «同名で上書き» と既存のプリセットを選べ、新しい名前は直接入力
"""
import json
import os
from _common import *  # noqa: F401,F403
from _common import app, sm, tmpdir, finish, run, QTest
from core import settings_share as ss
from ui.main_window import MainWindow
from ui.settings_share_dialogs import ExportDialog, ImportDialog, SAME, SKIP

_keep = []


def _set_presets():
    sm.save_quick_nav_presets({
        "default": [],
        "Anim": [{"label": "Cache", "path": "/proj/cache"}],
        "Model": [{"label": "Mdl", "path": "/proj/model"}],
        "Light": [{"label": "Lgt", "path": "/proj/light"}],
    })
    sm.save_auto_naming_for_preset(
        "Anim", [{"root": "/proj/cache", "template": "{shot}_anim"}], True)


def s1():
    d = tmpdir()
    _set_presets()
    sm.set("theme", "dark", save=False)
    sm.set("window_geometry", "MACHINE_GEOM", save=False)
    sm.set("last_path", "/somewhere/private", save=False)
    sm.set("maya_command_port", 12345, save=False)
    sm.save()

    # ── 1) 書き出しダイアログ: メイン＋プリセット 2 つ ──────────────
    dlg = ExportDialog(sm)
    _keep.append(dlg)
    assert not dlg.ok_btn.isEnabled(), "何も選んでいないのに書き出せる"
    dlg.main_cb.setChecked(True)
    for cb in dlg.preset_cbs:
        if cb.text() in ("Anim", "Model"):
            cb.setChecked(True)
    assert dlg.selected_presets() == ["Anim", "Model"], dlg.selected_presets()
    out = dlg.export_to(os.path.join(d, "team"))
    assert out.endswith(ss.EXT) and os.path.isfile(out), out
    raw = json.load(open(out, encoding="utf-8"))
    assert raw["format"] == ss.FORMAT
    st = raw["main"]["settings"]
    assert st.get("theme") == "dark", st
    for k in ("window_geometry", "last_path", "maya_command_port"):
        assert k not in st, ("PC 固有の値が書き出されている", k)
    assert set(raw["presets"]) == {"Anim", "Model"}
    assert raw["presets"]["Anim"]["naming"]["rules"], "プリセットの自動命名が入っていない"
    print("export: main + chosen presets, no machine-only values: OK")

    # ── 2) 受け取る側の状態に変える ─────────────────────────────
    sm.save_quick_nav_presets({"default": [], "Anim": [{"label": "Old", "path": "/x"}],
                               "Light": []})
    sm.set("theme", "light", save=False)
    sm.save()
    data = ss.read_share(out)

    imp = ImportDialog(sm, data, source_name="team")
    _keep.append(imp)
    names = [n for n, _cb in imp.rows]
    assert names == ["Anim", "Model"], names
    cb_anim = dict(imp.rows)["Anim"]
    cb_model = dict(imp.rows)["Model"]
    assert cb_anim.isEditable(), "右のプルダウンに入力できない"
    assert cb_anim.itemData(0) == SAME and (
        "上書き" in cb_anim.itemText(0) or "Overwrite" in cb_anim.itemText(0)), \
        cb_anim.itemText(0)
    items = [cb_anim.itemText(i) for i in range(cb_anim.count())]
    assert "Light" in items and "Anim" in items, ("既存のプリセットが選べない", items)
    # Model は新しい名前を直接入力
    cb_model.setEditText("Model_team")
    # メイン: 別名で保存、切り替えはしない
    imp.main_mode.setCurrentIndex(imp.main_mode.findData("new"))
    imp.main_name.setText("teamA")
    imp.switch_cb.setChecked(False)
    assert imp.validate() is None, imp.validate()
    info = imp.apply()
    p = sm.get_quick_nav_presets()
    assert p["Anim"] == [{"label": "Cache", "path": "/proj/cache"}], ("同名で上書きされていない", p["Anim"])
    assert p["Model_team"] == [{"label": "Mdl", "path": "/proj/model"}], p.keys()
    assert "Model" not in p, "入力した名前でなく元の名前で入った"
    assert sm.get_auto_naming_rule_list("Anim"), "自動命名が付いてこない"
    assert sm.get("theme") == "light", "切り替えないのにメインが当たった"
    store = ss.ProfileStore(sm)
    assert "teamA" in store.names() and "default" in store.names(), store.names()
    print("import: overwrite same name / typed new name / profile saved as new: OK")

    # ── 3) 既存のプリセットへ／読み込まない ─────────────────────
    imp2 = ImportDialog(sm, data)
    _keep.append(imp2)
    r = dict(imp2.rows)
    r["Anim"].setCurrentIndex(r["Anim"].findData(SKIP))
    r["Model"].setCurrentIndex(r["Model"].findText("Light"))
    imp2.main_mode.setCurrentIndex(imp2.main_mode.findData("skip"))
    assert imp2.preset_mapping() == {"Anim": None, "Model": "Light"}, imp2.preset_mapping()
    imp2.apply()
    assert sm.get_quick_nav_presets()["Light"] == [{"label": "Mdl", "path": "/proj/model"}]
    # 重なった行き先は弾く
    imp3 = ImportDialog(sm, data)
    _keep.append(imp3)
    r3 = dict(imp3.rows)
    r3["Anim"].setEditText("Same")
    r3["Model"].setEditText("Same")
    assert imp3.validate(), "同じ行き先を通してしまう"
    imp3.main_mode.setCurrentIndex(imp3.main_mode.findData("new"))
    imp3.main_name.setText("teamA")
    r3["Model"].setEditText("Other")
    assert imp3.validate(), "既存と同名のプロファイルを通してしまう"
    print("import into an existing preset / skip / duplicate checks: OK")

    # ── 4) プロファイルの切り替え（PC 固有の値は残る）────────────
    sm.set("window_geometry", "MACHINE_GEOM", save=False)
    assert store.active() == "default"
    assert store.switch("teamA")
    assert sm.get("theme") == "dark", "切り替えでメインが当たらない"
    assert sm.get("window_geometry") == "MACHINE_GEOM", "PC 固有の値が消えた"
    assert store.switch("default")
    assert sm.get("theme") == "light", "default に戻らない"
    try:
        store.delete("default")
        raise AssertionError("default を消せてしまう")
    except ss.ShareError:
        pass
    store.delete("teamA")
    assert "teamA" not in store.names()
    print("profiles: switch keeps machine values, default cannot be deleted: OK")

    # ── 5) 壊れたファイル ───────────────────────────────────────
    bad = os.path.join(d, "bad" + ss.EXT)
    open(bad, "w", encoding="utf-8").write('{"format": "other"}')
    try:
        ss.read_share(bad)
        raise AssertionError("別物のファイルを読んでしまう")
    except ss.ShareError:
        pass
    print("rejects a file that is not a share file: OK")

    # ── 6) ファイルメニューにある ───────────────────────────────
    w = MainWindow(settings_manager=sm)
    _keep.append(w)
    texts = []
    for a in w._menubar.actions():
        m = a.menu()
        if m is not None and m.title() in ("ファイル", "File"):
            texts = [x.text() for x in m.actions()]
    assert any("書き出し" in t or "Export" in t for t in texts), texts
    assert any("読み込み" in t or "Import" in t for t in texts), texts
    assert any(t in ("プロファイル", "Profile") for t in texts), texts
    assert w.profile_menu() is not None, "プロファイルのサブメニューが無い"
    w.profile_menu().aboutToShow.emit()      # 開いた時と同じ経路で中身を作る
    QTest.qWait(50)
    w.profile_menu().aboutToShow.emit()      # 2 回目も落ちない
    pt = [a.text() for a in w.profile_menu().actions()]
    assert "default" in pt, pt
    print("File menu has Export / Import / Profile: OK")
    finish(True)


from core.compat import Qt  # noqa: E402
run(s1, delay=300)
