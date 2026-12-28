# -*- coding: utf-8 -*-
"""起動の時、本体ができるまで先に出しておく窓（2026-12-26、全ツール共通の決まり）。

本体は最初の 1 回、作り終わるまで何も出ない。前に閉じた時と同じ場所・大きさで先に
窓を出し、今していることを 1 行で見せる。本体が出たら close() する。
"""
from core.compat import QApplication, QLabel, Qt, QVBoxLayout, QWidget
from core.diag import swallow as _swallow
from core.i18n import tr
from core.own_theme import apply_to_window, qss_vars
from core.ui_scale import dcss, fit_resize


class OpeningNote(QWidget):
    def __init__(self, sm, in_maya=False):
        super().__init__(None)
        self.setObjectName("mfmOpeningNote")
        self.setWindowTitle("Maya File Manager")
        # この窓を閉じただけでアプリが終わらないように
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        if in_maya:
            apply_to_window(self)
        self._label = QLabel(tr("画面を準備しています…", "Preparing the window…"), self)
        self._label.setStyleSheet(dcss("QLabel{background:%(surface)s;color:%(on_surface)s;}" % qss_vars()))
        self._label.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._label)
        fit_resize(self, 1200, 760)
        geom = sm.get("window_geometry")
        if geom:
            self.restoreGeometry(bytes.fromhex(geom))
            if QApplication.screenAt(self.geometry().center()) is None:
                av = QApplication.primaryScreen().availableGeometry()
                self.move(av.center() - self.rect().center())


def show_opening_note(sm, in_maya=False):
    """先に出す窓。出さない時・出せない時は None（起動は止めない）。

    コンパクトで終わった時は出さない（本体を見せずに直接コンパクトを出す決まり）。"""
    try:
        if bool(sm.get("compact_mode", False)):
            return None
        note = OpeningNote(sm, in_maya)
        note.show()
        note.repaint()
        from core.compat import QtCore
        QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
        return note
    except Exception as e:
        _swallow(e, "ui/opening_note.py show_opening_note")
        return None


def close_opening_note(note):
    if note is not None:
        try:
            note.close()
            note.deleteLater()
        except Exception as e:
            _swallow(e, "ui/opening_note.py close_opening_note")
