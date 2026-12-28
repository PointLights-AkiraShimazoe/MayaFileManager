# -*- coding: utf-8 -*-
"""幅の足りないプルダウンは «…» で終わり、マウスを乗せると全文が出る（2026-12-26）。

一番狭い幅で «Blender 5.3 (Stc» のように、文字の途中で切れていた。"""
from _common import QTest, finish, run, sm
from core.compat import QComboBox, QtGui, QtCore, QtWidgets

fails = []
LONG = "とても長い名前のプリセット_Project_MM_Dev_2026"


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def tip_of(c):
    """マウスを乗せた時に出る文。"""
    got = []
    real = QtWidgets.QToolTip.showText
    QtWidgets.QToolTip.showText = staticmethod(lambda _p, t, *_a: got.append(t))
    try:
        c.event(QtGui.QHelpEvent(QtCore.QEvent.ToolTip, QtCore.QPoint(3, 3),
                                 c.mapToGlobal(QtCore.QPoint(3, 3))))
    finally:
        QtWidgets.QToolTip.showText = real
    return got[0] if got else ""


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
    from ui.elide_combo import ElideCombo
    c = ElideCombo()
    c.addItems([LONG, "短い"])
    c.setToolTip("元の説明")
    c.setFixedWidth(90)
    c.show()
    check(c.shown_text().endswith("…") and LONG.startswith(c.shown_text()[:-1]),
          "入り切らない値は … で終わる（%s）" % c.shown_text())
    fm = c.fontMetrics()
    check(fm.horizontalAdvance(c.shown_text()) <= c.text_width(), "欄の中に収まる")
    check(c.currentText() == LONG, "選んでいる値は変わらない")
    tip = tip_of(c)
    check(LONG in tip and "元の説明" in tip, "マウスを乗せると全文と元の説明 %r" % tip)
    c.setCurrentIndex(1)
    check(c.shown_text() == "短い" and LONG not in tip_of(c), "収まる値はそのまま")
    c.grab()

    w = MainWindow(sm)
    w.show()
    w.resize(300, 900)
    QTest.qWait(1500)
    hdr = w._header_widget
    area = w._areas[0]
    combos = [x for x in hdr.findChildren(QComboBox) + area.findChildren(QComboBox)
              if x.isVisible() and not x.isEditable()]
    plain = [x.currentText() or x.objectName() for x in combos if not isinstance(x, ElideCombo)]
    check(len(combos) >= 6 and not plain, "本体のプルダウンは全部 … に対応（%d、残り %r）" % (len(combos), plain))
    for x in combos:
        x.addItem(LONG)
        x.blockSignals(True)
        x.setCurrentIndex(x.count() - 1)
        x.blockSignals(False)
    bad = [x.toolTip()[:12] for x in combos
           if not (x.shown_text().endswith("…") and x.fontMetrics().horizontalAdvance(x.shown_text()) <= x.text_width())]
    check(not bad, "長い値は全部 … で終わる %r" % bad)
    w.close()


run(step)
