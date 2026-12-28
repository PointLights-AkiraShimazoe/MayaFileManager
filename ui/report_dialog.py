# -*- coding: utf-8 -*-
"""ログの報告の最後の窓（ユーザー指示 2026-12-06）。

* メールアプリが本文入りで開いた時: «内容を確かめ、分かる範囲で記入し、zip を添付して送信してください» だけ
  （同じ本文を貼り付けさせるのは無駄）。本文が入らなかった時のために «本文をコピー» は控えめに残す
* 開けなかった時: 本文を見せて «コピー» で写せるようにする"""
from core.i18n import tr
from core.ui_scale import dpx, fit_minimum
from ui.dialog_util import apply_window_buttons
from core.compat import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QApplication, Qt,
)
from core.compat import QtWidgets as _QtW


class ReportMailDialog(QDialog):
    def __init__(self, zip_path, text, opened=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Maya File Manager — 不具合の報告", "Maya File Manager — Report a problem"))
        self.setObjectName("mfmReportMail")
        apply_window_buttons(self)
        self._text = text
        self.opened = bool(opened)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(dpx(14), dpx(14), dpx(14), dpx(12))
        lay.setSpacing(dpx(8))
        self.message = QLabel(
            tr("メールアプリを開きました。内容を確かめ、分かる範囲で記入し、zip を添付して送信してください。",
               "Your mail app is open. Check it, fill in what you can, attach the zip and send it.")
            if self.opened else
            tr("メールアプリを開けませんでした。下の本文をコピーし、zip を添付して送信してください。",
               "Could not open a mail app. Copy the text below, attach the zip and send it."))
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.zip_label = QLabel(zip_path)
        self.zip_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.zip_label.setToolTip(zip_path)
        lay.addWidget(self.zip_label)
        self.body = _QtW.QPlainTextEdit()
        self.body.setPlainText(text)
        self.body.setReadOnly(True)
        self.body.setMinimumSize(dpx(520), dpx(300))
        self.body.setVisible(not self.opened)
        lay.addWidget(self.body, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.copy_btn = QPushButton(tr("本文をコピー", "Copy text") if self.opened else tr("コピー", "Copy"))
        self.copy_btn.setToolTip(tr("メールに本文が入っていない時だけ使います", "Only if the body is missing in the mail")
                                 if self.opened else "")
        self.copy_btn.clicked.connect(self.copy)
        close = QPushButton(tr("OK", "OK") if self.opened else tr("閉じる", "Close"))
        close.clicked.connect(self.accept)
        if self.opened:
            close.setDefault(True)
        else:
            self.copy_btn.setDefault(True)
        row.addWidget(self.copy_btn)
        row.addWidget(close)
        lay.addLayout(row)
        if self.opened:
            fit_minimum(self, 480)

    def copy(self):
        QApplication.clipboard().setText(self._text)
        self.copy_btn.setText(tr("コピーしました", "Copied"))
