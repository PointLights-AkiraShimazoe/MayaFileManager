# -*- coding: utf-8 -*-
"""ドライブの一覧が «場所が決まった後» に届いても、欄は今の場所のドライブを出す（2026-12-26）。

一覧は裏で調べるので、先に場所が決まることがある。その時は合わせる相手がまだ無く、
一覧が届くと先頭（A:\\ など）が選ばれたままになっていた。"""
from _common import QTest, finish, make_panel, run, tmpdir
import os

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def step():
    b = make_panel()
    c = b._drive_combo
    here = tmpdir()
    b.navigate_to(here)
    QTest.qWait(1200)
    root = os.path.splitdrive(here)[0] + os.sep
    others = [d for d in ("A:\\", "B:\\") if d != root]
    drives = [(others[0], True), (others[1], False), (root, True)]
    moved = []
    b._on_drive_changed = moved.append

    c.clear()                              # 一覧がまだ届いていない
    b._sync_drive_combo(here)
    b._on_drives_ready(drives)
    check(c.currentData() == root, "後から届いた一覧で、今のドライブになる（%r）" % c.currentData())

    c.setCurrentIndex(0)                   # 食い違っていても、読み直しで合う
    b._on_drives_ready(drives)
    check(c.currentData() == root, "読み直すと、今の場所に合わせ直す（%r）" % c.currentData())

    # 今の場所が一覧に無い（ネットワークの \\\\server\\share など）時は、違うドライブを出さない
    keep = b._current_path
    b._current_path = "\\\\server\\share\\x"
    c.clear()
    b._on_drives_ready(drives)
    check(c.currentIndex() == -1, "一覧に無い場所なら空のまま（%r）" % c.currentText())
    b._current_path = keep
    b._on_drives_ready(drives)
    check(c.currentData() == root, "戻れば今のドライブになる")
    check(not moved, "合わせ直しで移動は始まらない %r" % moved)
    finish(not fails)


run(step)
