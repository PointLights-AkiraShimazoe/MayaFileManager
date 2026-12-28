# -*- coding: utf-8 -*-
"""他のツールで受けた指摘のうち MFM にも当てはまるもの（2026-12-26）。

- 起動は先に窓を出し、何をしているかを書く。本体が出たら消える。コンパクトの時は出さない
- カラムで複数選んだまま並び順・表示・大きさを変えても、選択が減らない
（一覧を送る ← → が端で反対側へ回るのは test_quick_look が見る）
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import QTest, app, find_item_wait, finish, make_panel, run, sm, tmpdir  # noqa: E402
from core.compat import QApplication, QComboBox, QLabel, QToolButton  # noqa: E402

fails = []


def check(c, m):
    print(("OK   " if c else "FAIL ") + m, flush=True)
    if not c:
        fails.append(m)


def notes():
    return [w for w in QApplication.topLevelWidgets()
            if w.objectName() == "mfmOpeningNote" and w.isVisible()]


def t_opening():
    import main
    import ui.main_window as mw
    seen = []
    real = mw.MainWindow

    class Spy(real):
        def __init__(self, *a, **k):
            seen.append([w.findChild(QLabel).text() for w in notes()])
            super().__init__(*a, **k)
    mw.MainWindow = Spy
    try:
        w = main._open_main_window(sm)
        app.processEvents()
        check(seen == [["画面を準備しています…"]], "本体を作る前に窓が出ている %r" % seen)
        check(w.isVisible() and not notes(), "本体が出たら消える")
        w.close()
        sm.set("compact_mode", True, save=False)
        from ui.opening_note import show_opening_note
        check(show_opening_note(sm) is None and not notes(), "コンパクトの時は出さない")
        sm.set("compact_mode", False, save=False)

        class Broken(real):
            def __init__(self, *a, **k):
                raise RuntimeError("x")
        mw.MainWindow = Broken
        try:
            main._open_main_window(sm)
        except RuntimeError:
            pass
        check(not notes(), "本体を作れなかった時も残らない")
    finally:
        mw.MainWindow = real


def t_selection():
    root = tmpdir()
    for i, n in enumerate(("a.ma", "b.ma", "c.ma")):
        with open(os.path.join(root, n), "w") as f:
            f.write("x" * (i + 1))
    b = make_panel(1100, 600)
    b.navigate_to(root)
    want = {"a.ma", "c.ma"}
    cv, _r, _i = find_item_wait(b, "a.ma")
    b.select_paths_when_visible([os.path.join(root, n) for n in sorted(want)])

    def sel():
        return {os.path.basename(p) for p in b._get_selected_paths() if p.endswith(".ma")}
    for _ in range(60):
        if sel() == want:
            break
        QTest.qWait(50)
    check(sel() == want, "2 件を選んだ %r" % sel())
    hdr = next(w for w in cv.children() if getattr(w, "objectName", lambda: "")() == "mfmColHeader")
    combo = hdr.findChild(QComboBox)
    for i in list(range(combo.count())) + [0]:
        combo.setCurrentIndex(i)
        QTest.qWait(60)
        check(sel() == want, "並び替え %s で選択が残る %r" % (combo.itemText(i), sel()))
    hdr.findChild(QToolButton, "mfmOrder").click()
    QTest.qWait(60)
    check(sel() == want, "昇順／降順で選択が残る %r" % sel())
    grid = next(x for x in hdr.findChildren(QToolButton) if x.property("mfmIcon") == "grid")
    for _ in range(2):
        grid.click()
        QTest.qWait(120)
        check(sel() == want, "リスト⇄サムネイルで選択が残る %r" % sel())
    for mode in ("list", "thumb"):
        b._column_view.set_item_size_all(64, mode)
        QTest.qWait(60)
        check(sel() == want, "表示サイズ（%s）で選択が残る %r" % (mode, sel()))


def steps():
    try:
        t_opening()
        t_selection()
    except Exception as e:
        import traceback
        traceback.print_exc()
        check(False, "例外 %r" % e)
    finish(not fails)


run(steps, delay=300)
