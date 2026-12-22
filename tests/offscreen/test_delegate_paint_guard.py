# -*- coding: utf-8 -*-
"""r159: 描画の途中で «予期しないエラー» のダイアログが出た（ユーザー報告 2026-12-22）。
デリゲートの paint は、QPainter 以外が渡されても・中で例外が起きても外へ出さない。"""
import sys
from _common import *  # noqa: F401,F403
from _common import app, make_panel, finish, run
from core.compat import QModelIndex, QPainter, QPixmap, QListView
try:
    from PySide6.QtWidgets import QStyleOptionViewItem
except ImportError:
    from PySide2.QtWidgets import QStyleOptionViewItem
from ui.browser_delegates import StatusBadgeDelegate, ThumbnailDelegate

FAILS = []
hooked = []
sys.excepthook = lambda *a: hooked.append(a)


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def main():
    view = QListView()
    d1 = StatusBadgeDelegate(lambda i: "", view)
    opt = QStyleOptionViewItem()
    # 1) QPainter ではない物が渡される（PySide の取り違え）
    for d in (d1,):
        try:
            r = d.paint(opt, opt, QModelIndex())
            check(r is None, "%s: QPainter 以外でも例外を出さない" % type(d).__name__)
        except Exception as e:
            check(False, "%s: 例外が出た %r" % (type(d).__name__, e))
    # 2) 中で例外
    d1._is_expanded_index = lambda i: (_ for _ in ()).throw(RuntimeError("x"))
    pm = QPixmap(10, 10)
    p = QPainter(pm)
    try:
        d1.paint(p, opt, QModelIndex())
        check(True, "中の例外も外へ出さない")
    except Exception as e:
        check(False, "中の例外が外へ出た %r" % (e,))
    p.end()
    # 3) 通常の描画は今までどおり（例外なし）
    d2 = StatusBadgeDelegate(lambda i: "", view)
    p = QPainter(pm)
    d2.paint(p, opt, QModelIndex())
    p.end()
    app.processEvents()
    check(not hooked, "例外のダイアログ（excepthook）が呼ばれない")
    finish(not FAILS)


run(main, delay=300)
