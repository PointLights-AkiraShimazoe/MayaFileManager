# -*- coding: utf-8 -*-
"""幅が足りない時に、値の末尾を «…» にするプルダウン（2026-12-26）。

普通の QComboBox は入り切らない文字を途中で切るだけで、切れている事が分からない。
マウスを乗せると、全文と元の説明を出す。"""
from core.compat import QComboBox, Qt, QtCore, QtWidgets
from core.ui_scale import dpx


class ElideCombo(QComboBox):

    def _option(self):
        o = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(o)
        return o

    def text_width(self) -> int:
        """文字に使える幅。"""
        o = self._option()
        S = QtWidgets.QStyle
        r = self.style().subControlRect(S.CC_ComboBox, o, S.SC_ComboBoxEditField, self)
        w = r.width() - dpx(2)
        if not o.currentIcon.isNull():
            w -= o.iconSize.width() + dpx(4)
        return max(0, w)

    def shown_text(self) -> str:
        """画面に出る文字（入り切れば値のまま）。"""
        return self.fontMetrics().elidedText(self.currentText(), Qt.ElideRight, self.text_width())

    def paintEvent(self, ev):
        if self.isEditable():
            return super().paintEvent(ev)
        p = QtWidgets.QStylePainter(self)
        o = self._option()
        p.drawComplexControl(QtWidgets.QStyle.CC_ComboBox, o)
        o.currentText = self.shown_text()
        p.drawControl(QtWidgets.QStyle.CE_ComboBoxLabel, o)
        p.end()

    def event(self, ev):
        if ev.type() == QtCore.QEvent.ToolTip and not self.isEditable():
            full = self.currentText()
            if full and self.shown_text() != full:
                tip = self.toolTip()
                QtWidgets.QToolTip.showText(ev.globalPos(), full + ("\n\n" + tip if tip else ""), self)
                return True
        return super().event(ev)
