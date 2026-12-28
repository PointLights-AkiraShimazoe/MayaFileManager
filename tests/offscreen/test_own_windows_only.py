# -*- coding: utf-8 -*-
"""Maya やほかのツールの部品に触れない（2026-12-26）。

アプリ中の部品を数える呼び方（topLevelWidgets / allWidgets）と、アプリ全体のイベント
フィルタを、操作の終わり・コンパクト表示・常に手前・前面の判定で使わない。"""
from _common import QTest, finish, flush_deleted, run, sm
from core.compat import QDialog, QMainWindow, QMenu, QMessageBox, QtWidgets

fails, broad = [], []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def forbid():
    for name in ("topLevelWidgets", "allWidgets"):
        real = getattr(QtWidgets.QApplication, name)

        def spy(*_a, _n=name, _r=real):
            broad.append(_n)
            return _r()
        setattr(QtWidgets.QApplication, name, staticmethod(spy))


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    from ui.main_window import MainWindow
    maya = QMainWindow()                   # «Maya» と、ほかのツールの窓
    maya.show()
    other = QDialog(maya)
    other.show()
    w = MainWindow(sm)
    w.show()
    QTest.qWait(1500)
    forbid()

    # 操作の終わり: 開いているエリアの状態を取り直し、知らせは MFM の窓に出す
    from core import integrations
    from ui import browser_delegates as bd
    asked = []
    mgr = integrations.get_manager()
    mgr.refresh = lambda p: asked.append(p)
    other.activateWindow()
    QTest.qWait(50)
    bd._on_integration_action_finished(True, "Perforce", "済み")
    mine = [a.browser._current_path for a in w._areas]
    check(asked and set(mine) <= set(asked), "開いているエリアだけ取り直す %r" % asked)
    check("済み" in w.statusBar().currentMessage(), "知らせは MFM の窓に出る")
    parents = []
    real_warning = QMessageBox.warning
    bd.QMessageBox.warning = staticmethod(lambda p, *_a, **_k: parents.append(p))
    bd._on_integration_action_finished(False, "Perforce", "失敗")
    bd.QMessageBox.warning = real_warning
    check(parents == [w], "失敗の知らせの親は MFM の窓")
    check(not broad, "操作の終わり: アプリ中の部品を数えない %r" % broad)

    # コンパクト表示: 道具窓とメニューは自分の窓の下から見つける
    del broad[:]
    c = w._compact()
    tool = QDialog(w._areas[0].browser)
    tool.show()
    menu = QMenu(w)
    menu.addAction("x")
    menu.popup(w.pos())
    QTest.qWait(50)
    names = c._tool_window_list()
    check(tool in names and menu in names and other not in names and maya not in names,
          "本体から開いた窓だけを同伴する（%d）" % len(names))
    menu.close()
    c._cursor_inside()
    check(not broad, "コンパクト表示: アプリ中の部品を数えない %r" % broad)

    # 常に手前: 自分から出た窓だけを上げる
    del broad[:]
    from core import win_topmost
    lifted = {}
    real_top = win_topmost.set_topmost
    win_topmost.set_topmost = lambda x, on: (lifted.__setitem__(x, on), True)[1]
    from ui.topmost_keeper import TopmostKeeper
    k = TopmostKeeper(w)
    seen = []
    real_filter = TopmostKeeper.eventFilter
    TopmostKeeper.eventFilter = lambda s, o, e: (seen.append(o), real_filter(s, o, e))[1]
    k.set_active(True)
    check(lifted.get(tool) is True and other not in lifted, "今出ている自分の窓を上げる")
    other.hide()
    other.show()
    QTest.qWait(50)
    check(other not in seen and maya not in seen, "ほかの窓の出来事は受け取らない")
    w.activateWindow()
    QTest.qWait(50)
    late = QDialog(w)
    late.setModal(True)
    late.show()
    QTest.qWait(100)
    check(lifted.get(late) is True, "後から出た確認の窓も上げる")
    inner = QDialog(late)
    inner.setModal(True)
    inner.show()
    QTest.qWait(100)
    check(lifted.get(inner) is True, "窓から出た窓も上げる")
    inner.close()
    late.close()
    orphan = QDialog()                     # 親の無い確認（静的関数など）
    orphan.setModal(True)
    orphan.show()
    QTest.qWait(100)
    check(lifted.get(orphan) is True, "親の無い確認の窓も上げる")
    orphan.close()
    k.set_active(False)
    check(lifted.get(tool) is False, "切ると戻す")
    win_topmost.set_topmost = real_top
    TopmostKeeper.eventFilter = real_filter
    check(not broad, "常に手前: アプリ中の部品を数えない %r" % broad)

    # 前面の判定
    del broad[:]
    win_topmost.app_is_foreground()
    check(not broad, "前面の判定: アプリ中の部品を数えない %r" % broad)
    real_fg = win_topmost.foreground_hwnd
    win_topmost.foreground_hwnd = lambda: int(ctypes_desktop())
    check(win_topmost.foreground_is_mine() is False, "ほかのプロセスが前なら自分ではない")
    win_topmost.foreground_hwnd = real_fg

    # コンパクトを使っていない間は、アプリ全体のイベントを見ない
    check(not c._centering, "コンパクトを使っていない間は、アプリ全体を見張らない")
    tool.close()
    w.close()
    maya.close()
    flush_deleted()


def ctypes_desktop():
    import ctypes
    ctypes.windll.user32.GetShellWindow.restype = ctypes.c_void_p
    return ctypes.windll.user32.GetShellWindow() or 0


run(step)
