# -*- coding: utf-8 -*-
"""言語の «今すぐ反映» と、窓の作り直しで失ってはいけないもの（2026-12-26）。"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import QTest, app, finish, i18n, run, sm, tmpdir  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def wait(cond, ms=6000):
    for _ in range(ms // 50):
        if cond():
            return True
        QTest.qWait(50)
    return cond()


def step():
    # 値の読み替えと OS の言語
    for old, new in (("auto", "system"), ("", "system"), (None, "system"), ("ja", "ja"),
                     ("en", "en"), ("fr", "system"), ("ja_JP", "ja"), ("en-US", "en")):
        check(i18n.normalize(old) == new, "normalize(%r) → %s" % (old, new))
    check([v for _l, v in i18n.lang_items()] == ["system", "ja", "en"], "選択肢の保存値")

    root = tmpdir("mfm_carry_")
    for n in ("a.ma", "b.ma", "c.ma", "d.txt"):
        open(os.path.join(root, n), "w").close()
    w = MainWindow(settings_manager=sm)
    w.resize(1200, 800)
    w.show()
    QTest.qWait(300)
    b = w._areas[0].browser
    b.navigate_to(root)
    paths = [os.path.join(root, n) for n in ("a.ma", "b.ma")]
    check(wait(lambda: all(b._column_view._proxy_index_for_path(p).isValid() for p in paths)), "一覧が出る")
    b._proxy.set_column_filter(root, ".ma")
    b.select_paths_when_visible(paths)
    norm = lambda ps: sorted(os.path.normcase(os.path.normpath(p)) for p in ps)
    sel = lambda br: norm(br._column_view._drop_ancestor_dirs(br._get_selected_paths()))
    check(wait(lambda: sel(b) == norm(paths)), "2 件を選んだ %r" % sel(b))
    w._areas[0].bookmark_panel._filter_edit.setText("bmf")

    # 書きかけの道具窓: 設定（保存していないチェックと別のタブ）・一括リネーム・クイックナビ
    w._open_settings()
    d = w._settings_dlg
    d._tabs.setCurrentIndex(1)
    hidden = not d._col_slide_cb.isChecked()
    d._col_slide_cb.setChecked(hidden)
    d._thumb_cache_spin.setValue(321)
    w._open_batch_rename(paths)
    r = w._batch_rename_dlg._rule_rows[0]
    r._replace_find_edit.setText("a")
    r._replace_repl_edit.setText("zz")
    w._batch_rename_dlg._add_rule()._mode_combo.setCurrentIndex(1)
    w._areas[0].quick_nav._edit_presets()
    q = w._areas[0].quick_nav._mfm_qn_editor
    q._add_item("書きかけ", root)
    n_items = len(q._rows)
    check(d.windowTitle() == "設定", "切替の前は日本語")

    # 設定画面の選択肢から English へ（人が選んだ時のシグナル）
    seen = []
    orig = w._spawn_replacement
    w._spawn_replacement = lambda: seen.append(orig()) or seen[-1]
    d._lang_combo.setCurrentIndex(2)
    d._lang_combo.activated.emit(2)
    check(bool(seen), "選んだ時点で作り直す")
    n = seen[0]
    wait(lambda: getattr(n, "_batch_rename_dlg", None) is not None)
    nb = n._areas[0].browser
    check(sm.get("ui_language") == "en" and i18n.current_lang() == "en", "保存値と今の言語が en")
    check(wait(lambda: norm([nb.current_path()]) == norm([root])), "見ていた場所が同じ")
    check(nb._proxy.get_column_filter(root) == ".ma", "カラムのフィルタが残る")
    check(wait(lambda: sel(nb) == norm(paths)), "選択が残る %r" % sel(nb))
    check(n._areas[0].bookmark_panel._filter_edit.text() == "bmf", "ブックマークのフィルタが残る")
    s2 = n._settings_dlg
    check(s2 is not None and s2.windowTitle() == "Settings", "設定が英語で開き直る")
    check(s2._tabs.currentIndex() == 1 and s2._col_slide_cb.isChecked() == hidden
          and s2._thumb_cache_spin.value() == 321, "設定の書きかけとタブが残る")
    b2 = n._batch_rename_dlg
    check(b2 is not None and b2.windowTitle() == "Batch Rename" and len(b2._rule_rows) == 2
          and b2._rule_rows[0]._replace_repl_edit.text() == "zz"
          and b2._rule_rows[1]._mode_combo.currentIndex() == 1, "一括リネームの書きかけが残る")
    q2 = n._areas[0].quick_nav._mfm_qn_editor
    check(q2 is not None and len(q2._rows) == n_items
          and any(x.get_item().get("label") == "書きかけ" for x in q2._rows), "クイックナビの書きかけが残る")

    # Undo の表示名は切替後の言語で出る
    from core.undo_stack import RenameOp
    op = RenameOp(paths[0], paths[0] + "x")
    check(op.label.startswith("Rename"), "Undo の名前が英語 %r" % op.label)
    i18n.set_language("ja")
    check(op.label.startswith("名前変更"), "同じ記録が日本語でも出る")
    from core.compat import QMessageBox
    if i18n._qt_translation_file():
        box = QMessageBox(QMessageBox.Question, "t", "x", QMessageBox.Yes | QMessageBox.Cancel)
        t = box.button(QMessageBox.Yes).text()
        check("はい" in t, "標準ボタンが日本語 %r" % t)
        i18n.set_language("en")
        box = QMessageBox(QMessageBox.Question, "t", "x", QMessageBox.Yes)
        check("Yes" in box.button(QMessageBox.Yes).text(), "標準ボタンが英語へ戻る")
    else:
        print("SKIP qtbase_ja.qm が無い環境")
    finish(not fails)


run(step, delay=500, timeout=60000)
