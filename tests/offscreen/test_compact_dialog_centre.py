# -*- coding: utf-8 -*-
"""コンパクトで畳んでいる間に出たダイアログの置き場所（ユーザー指示 2026-12-02）。

«ダイアログが毎回コンパクトだと画面左上に出るのも意味がわかりません。
  コンパクトが展開されている場合の中央に表示すべきです。»
畳んでいる間、本体は画面の外へ退けてある。本体を親に持つダイアログは
«開いたら本体が来る矩形» の中央に出ること。"""
from _common import *  # noqa: F401,F403
from _common import finish, sm, app

from core.compat import QWidget, QDialog, QRect, QPoint, QLabel, QVBoxLayout
from ui.compact_mode import CompactController

ok = True


def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok = ok and bool(cond)


win = QWidget()
win.resize(400, 300)
win.move(-5000, -5000)            # 畳んでいる間は画面の外
win.show()
ctl = CompactController(win, sm)
ctl._active = True
ctl.watch_dialogs(True)
ctl._expanded = False
puck = QWidget()
puck.resize(40, 40)
puck.move(60, 50)
puck.show()
ctl._puck = puck
ctl._win_rect = QRect(50, 40, 400, 300)
ctl._puck_anchor = QPoint(50, 40)     # パックは (10, 10) 動いた
app.processEvents()
exp = ctl.expanded_rect()
check(exp == QRect(60, 50, 400, 300), "開いた時の本体の矩形（%r）" % exp)

d = QDialog(win)
QVBoxLayout(d).addWidget(QLabel("x"))
d.resize(160, 80)
d.show()
app.processEvents()
c = d.frameGeometry().center()
want = exp.center()
check(abs(c.x() - want.x()) <= 3 and abs(c.y() - want.y()) <= 3,
      "畳み中のダイアログは開いた時の本体の中央（%r / %r）" % (c, want))
d.close()

# 開いている時は Qt の置き方のまま（動かさない）
ctl._expanded = True
check(not ctl.wants_recentre(), "開いている時は置き場所を直さない")
finish(ok)
