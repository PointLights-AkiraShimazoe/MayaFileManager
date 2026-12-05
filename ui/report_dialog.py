# -*- coding: utf-8 -*-
"""ログの報告の最後の窓（ユーザー指示 2026-12-06）。

«コピーできるボタンを用意して、本文を見える状態で出すべき。長い文面は不要。
  端的に «zip を添付して、本文は下をコピー＆ペーストして送信してください» でよい»"""
import os

from core.i18n import tr
from ui.dialog_util import apply_window_buttons
from core.compat import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QApplication, Qt,
)
from core.compat import QtWidgets as _QtW


class ReportMailDialog(QDialog):
    def __init__(self, zip_path, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Maya File Manager — 不具合の報告", "Maya File Manager — Report a problem"))
        self.setObjectName("mfmReportMail")
        apply_window_buttons(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(8)
        self.message = QLabel(tr("zip を添付して、本文は下をコピー＆ペーストして送信してください。",
                                 "Attach the zip, then copy and paste the text below and send it."))
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.zip_label = QLabel(zip_path)
        self.zip_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.zip_label.setToolTip(zip_path)
        lay.addWidget(self.zip_label)
        self.body = _QtW.QPlainTextEdit()
        self.body.setPlainText(text)
        self.body.setReadOnly(True)
        self.body.setMinimumSize(520, 300)
        lay.addWidget(self.body, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.copy_btn = QPushButton(tr("コピー", "Copy"))
        self.copy_btn.setDefault(True)
        self.copy_btn.clicked.connect(self.copy)
        close = QPushButton(tr("閉じる", "Close"))
        close.clicked.connect(self.accept)
        row.addWidget(self.copy_btn)
        row.addWidget(close)
        lay.addLayout(row)

    def copy(self):
        QApplication.clipboard().setText(self.body.toPlainText())
        self.copy_btn.setText(tr("コピーしました", "Copied"))
