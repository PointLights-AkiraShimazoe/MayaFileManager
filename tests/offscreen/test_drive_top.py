# -*- coding: utf-8 -*-
"""r166（ユーザー報告 2026-12-25）:
 1. アドレス欄に «D:/» を入れて Enter → ドライブの天辺へ（同じドライブの中にいても）
 2. 一番右のカラムの帯を右へ引くと、そのカラムが広がって見える（左のカラムは変わらない）"""
import os
from _common import *  # noqa: F401,F403
from _common import app, make_panel, columns, tmpdir, finish, run, QTest
from core.compat import Qt, QPoint

root = os.path.realpath(tmpdir())
deep = os.path.join(root, "sc03", "sh020", "anim")
os.makedirs(deep)
open(os.path.join(deep, "shot.ma"), "w").close()
TOP = os.path.splitdrive(root)[0] + os.sep
b = make_panel(1100, 650)
cv = b._column_view
FAILS = []


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def n(p):
    return os.path.normcase(os.path.normpath(p or ""))


def wait(fn, t=8000):
    k = 0
    while k < t:
        if fn():
            return True
        QTest.qWait(100)
        k += 100
    return False


def paths():
    return [n(cv._path_for_index(c.rootIndex())) for c in columns(b)]


def typ(t):
    b._addr_bar.dir_edit.setText(t)
    b._addr_bar.dir_edit.returnPressed.emit()


def go():
    b.navigate_to(deep)
    ok = wait(lambda: n(b._current_path) == n(deep) and paths()[-1:] == [n(deep)])
    QTest.qWait(3000)              # 後から来る自己修復（2.6 秒後まで）が済むのを待つ
    return ok


def at_top(tag, top=TOP):
    ok = wait(lambda: paths() == [n(top)] and n(b._current_path) == n(top))
    QTest.qWait(3000)              # 自己修復の後も天辺のまま
    c = columns(b)
    check(ok and paths() == [n(top)] and c[0].x() == 0 and cv.horizontalScrollBar().value() == 0,
          "%s → 天辺のカラムだけ %r cur=%r" % (tag, paths(), b._current_path))


def s():
    check(go(), "深いフォルダ")
    cases = ["/"] if os.name != "nt" else [TOP.replace("\\", "/"), TOP, TOP[:2], "/"]
    for t in cases:
        typ(t)
        at_top("%r と Enter" % t)
        check(n(b._addr_bar.text()) == n(TOP), "欄も天辺 %r" % b._addr_bar.text())
        check(go(), "天辺から深いフォルダへ戻れる")
    # 天辺で項目を選んだ後、自己修復が選択を消さない
    # ▲ で天辺まで
    for _ in range(30):
        if n(b._current_path) == n(TOP):
            break
        b._go_up()
        QTest.qWait(80)
    at_top("▲ を続けて")
    b._go_back()
    check(wait(lambda: len(columns(b)) >= 2), "↶ で 1 つ下へ戻る %r" % paths())
    b._go_forward()
    at_top("↷")
    if os.name == "nt":
        go()
        i = next((k for k in range(b._drive_combo.count())
                  if n(str(b._drive_combo.itemData(k))) == n(TOP)), -1)
        if i >= 0:
            b._drive_combo.setCurrentIndex(i)
            b._drive_combo.activated.emit(i)
            at_top("今と同じドライブを選び直す")
        other = os.path.splitdrive(os.path.abspath(__file__))[0] + os.sep
        if n(other) != n(TOP):
            typ(other.replace("\\", "/"))
            at_top("別のドライブ %s" % other, other)
    # 2) 一番右のカラムの帯
    go()
    cols = columns(b)
    last, prev = cols[-1], cols[-2]
    w0, p0, x0 = last.width(), prev.width(), last.x()
    h = last._mfm_resize_handle
    c = QPoint(6, 60)
    g0 = h.mapToGlobal(c)
    QTest.mousePress(h, Qt.LeftButton, Qt.NoModifier, c)
    for k in range(1, 6):
        QTest.mouseMove(h, h.mapFromGlobal(g0 + QPoint(24 * k, 0)))
        QTest.qWait(30)
    vw = cv.viewport().width()
    check(last.width() == w0 + 120 and prev.width() == p0, "掴んだカラムだけ広がる %d→%d 左 %d→%d" % (w0, last.width(), p0, prev.width()))
    check(last.x() + last.width() <= vw and last.x() < x0 and 0 <= h.x() < vw,
          "広がった分が見えて、帯も窓の中に残る x %d→%d" % (x0, last.x()))
    QTest.mouseMove(h, h.mapFromGlobal(g0))
    QTest.qWait(60)
    QTest.mouseRelease(h, Qt.LeftButton, Qt.NoModifier, h.mapFromGlobal(g0))
    check(last.width() == w0 and last.x() == x0, "戻せば元どおり %d x=%d" % (last.width(), last.x()))
    # 途中のカラムは、今までどおり右側だけが動く
    QTest.qWait(200)
    x1, w1 = prev.x(), prev.width()
    cv.set_column_width_for_view(prev, w1 - 40)
    check(prev.width() == w1 - 40 and last.x() >= prev.x(), "途中のカラムは今までどおり")
    finish(not FAILS)


run(s, delay=600, timeout=110000)
