# -*- coding: utf-8 -*-
"""処理中の表示（r161、ユーザー指示 2026-12-22）。

  「保存行為なので、何も動いて無いように見える上、フリーズしていて、クリックすると
    応答なしの見た目までなります。動かしては行けない状態なのであれば、そうわかるように
    してください。」

対象のウィンドウに重ねて «保存中  34%  12 秒» を出す。
  block=True  … 全面を覆い、操作を受け付けない（待つカーソル）
  block=False … 中央の札だけ。下の操作はそのまま使える
処理そのものは必ず別スレッドで行うこと（ここは表示だけ。回る印が止まったら
本当に止まっている合図になる）。"""
import time

from core.compat import (
    Qt, QTimer, QWidget, QLabel, QProgressBar, QVBoxLayout, QFrame, QColor, QPainter,
    QtCore as _QtCore,
)
from core.diag import swallow as _swallow
from core.i18n import tr
from core.own_theme import qss_vars
from core.ui_scale import dcss, dpx, fit_minimum



class BusyOverlay(QWidget):
    def __init__(self, target, text: str, block: bool = True, delay_ms: int = 0):
        super().__init__(target)
        v = qss_vars()
        self._block = block
        self._text, self._pct = text, None
        self._t0, self._i = time.monotonic(), 0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not block)
        box = QFrame(self)
        box.setObjectName("mfmBusyBox")
        box.setStyleSheet(
            dcss("#mfmBusyBox{background:%(surface_container_high)s;border:1px solid %(hairline_strong)s;"
            "border-radius:%(r_l)spx;} QLabel{color:%(on_surface)s;font-size:%(body_px)spx;background:transparent;}" % v))
        lay = QVBoxLayout(box)
        lay.setContentsMargins(dpx(22), dpx(14), dpx(22), dpx(14))
        lay.setSpacing(dpx(8))
        self._label = QLabel(box)
        self._label.setAlignment(Qt.AlignCenter)
        self._bar = QProgressBar(box)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(dpx(6))
        self._bar.setRange(0, 0)
        lay.addWidget(self._label)
        lay.addWidget(self._bar)
        self._box = box
        fit_minimum(box, 240)
        if block:
            self.setCursor(Qt.WaitCursor)
            self.setFocusPolicy(Qt.StrongFocus)
        target.installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._tick()
        self._place()
        if delay_ms > 0:             # 一瞬で終わる確認では出さない（ちらつき防止）
            self.hide()
            self._delay = QTimer(self)
            self._delay.setSingleShot(True)
            self._delay.timeout.connect(self._appear)
            self._delay.start(delay_ms)
        else:
            self._appear()

    def _appear(self):
        self.show()
        self.raise_()
        if self._block:
            self.setFocus()

    def set_state(self, text=None, pct=None):
        """別スレッドから呼んでよい（値を置くだけ。描くのはタイマー）。"""
        if text is not None:
            self._text = text
        self._pct = pct

    def stop(self):
        try:
            self._timer.stop()
            if getattr(self, "_delay", None) is not None:
                self._delay.stop()
            p = self.parentWidget()
            if p is not None:
                p.removeEventFilter(self)
            self.hide()
            self.deleteLater()
        except RuntimeError as _e:           # 親ごと消えた後
            _swallow(_e, "ui/busy_overlay.py stop")

    def _tick(self):
        self._i += 1
        sec = int(time.monotonic() - self._t0)
        pct = self._pct
        s = self._text
        if pct is not None:
            s += "  %d%%" % pct
        if sec >= 2:
            s += "  " + tr("%d 秒", "%d s") % sec
        self._label.setText(s)
        if pct is None:
            if self._bar.maximum() != 0:
                self._bar.setRange(0, 0)
        else:
            self._bar.setRange(0, 100)
            self._bar.setValue(int(pct))
        self._place()

    def _place(self):
        p = self.parentWidget()
        if p is None:
            return
        if self.geometry() != p.rect():
            self.setGeometry(p.rect())
        self._box.adjustSize()
        r = self._box.rect()
        self._box.move((self.width() - r.width()) // 2, (self.height() - r.height()) // 2)

    def eventFilter(self, obj, ev):
        if ev.type() == _QtCore.QEvent.Resize:
            self._place()
        return False

    def paintEvent(self, _ev):
        if self._block:
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(0, 0, 0, 120))
            p.end()

    # 覆っている間はキーも通さない
    def keyPressEvent(self, ev):
        ev.accept()

    def focusNextPrevChild(self, _n):
        return False
