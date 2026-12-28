# -*- coding: utf-8 -*-
"""2〜3 択の «横並びの切り替え»（全ツール共通の UI の決まり、2026-12-26）。

開かないと選べないプルダウンの代わりに、選択肢を並べて見せる。
使う側を変えずに済むよう、口は QComboBox に寄せる
（addItem(s) / currentIndex / currentData / findData / activated / currentIndexChanged）。
色と形は theme_engine の QFrame#tray が決める。"""
from core.compat import Qt, QFrame, QHBoxLayout, QPushButton, QSizePolicy, Signal
from core.ui_scale import dpx


class SegmentedSwitch(QFrame):
    activated = Signal(int)              # 人が選んだ時だけ
    currentIndexChanged = Signal(int)    # プログラムから変えた時も

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("tray")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(dpx(2))
        self._btns, self._data, self._cur = [], [], -1

    def addItem(self, text, data=None):
        i = len(self._btns)
        b = QPushButton(text, self)
        b.setCheckable(True)
        b.setAutoDefault(False)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _c=False, n=i: self._pick(n))
        self._lay.addWidget(b)
        self._btns.append(b)
        self._data.append(data)
        if self._cur < 0:
            self.setCurrentIndex(0)

    def addItems(self, texts):
        for t in texts:
            self.addItem(t)

    def _pick(self, i):
        self.setCurrentIndex(i)
        self._sync()                     # 押し直しても OFF にしない
        self.activated.emit(i)

    def _sync(self):
        for n, b in enumerate(self._btns):
            b.setChecked(n == self._cur)

    def setCurrentIndex(self, i):
        if not 0 <= i < len(self._btns) or i == self._cur:
            return
        self._cur = i
        self._sync()
        self.currentIndexChanged.emit(i)

    def count(self):
        return len(self._btns)

    def currentIndex(self):
        return self._cur

    def currentText(self):
        return self.itemText(self._cur)

    def currentData(self):
        return self.itemData(self._cur)

    def itemText(self, i):
        return self._btns[i].text() if 0 <= i < len(self._btns) else ""

    def itemData(self, i):
        return self._data[i] if 0 <= i < len(self._data) else None

    def findData(self, data):
        return self._data.index(data) if data in self._data else -1

    def findText(self, text):
        return next((n for n, b in enumerate(self._btns) if b.text() == text), -1)

    def button(self, i):
        return self._btns[i]
