# -*- coding: utf-8 -*-
"""名前の衝突ダイアログ（r87）

D&D やペーストで «移動先に同じ名前がある» 時に出す。
選択肢は Explorer と同じ 3 つ:

  - 上書き        … 既存を置き換える（フォルダ同士なら中身を統合）
  - 名前を変えて  … 連番（name_1）を付けて両方残す
  - スキップ      … その項目は移動しない

「残りすべてに適用」を ON にすると、以降の衝突は同じ選択で自動処理する。
ダイアログを閉じる／キャンセルしたら «操作全体を中止»（= cancelled）。
"""

import os
from datetime import datetime

from core.compat import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QCheckBox,
)
from core.i18n import tr
from core.ui_scale import dpx, fit_minimum


def _info(path: str) -> str:
    """サイズと更新日時（判断材料。取れなければ空）。"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    if os.path.isdir(path):
        size = tr("フォルダ", "Folder")
    else:
        n = float(st.st_size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unit == "TB":
                size = "%.0f %s" % (n, unit) if unit == "B" else "%.1f %s" % (n, unit)
                break
            n /= 1024
    return "%s　|　%s" % (size, datetime.fromtimestamp(st.st_mtime)
                          .strftime("%Y-%m-%d %H:%M"))


class ConflictDialog(QDialog):
    """戻り値は exec 後に choice() / apply_to_all() で取る。
    reject（×・Esc・キャンセル）＝操作全体の中止。"""

    OVERWRITE = "overwrite"
    RENAME = "rename"
    SKIP = "skip"

    def __init__(self, src: str, dst: str, remaining: int = 0, parent=None,
                 copy: bool = False, verb: str = None):
        super().__init__(parent)
        # verb: "move" / "copy" / "extract"（r159: 解凍でも同じダイアログを使う）
        verb = verb or ("copy" if copy else "move")
        _V = {"move": (tr("移動先", "destination"), tr("移動するもの:", "Moving:"),
                       tr("名前を変えて移動", "Keep both")),
              "copy": (tr("コピー先", "destination"), tr("コピーするもの:", "Copying:"),
                       tr("名前を変えてコピー", "Keep both")),
              "extract": (tr("解凍先", "destination"), tr("解凍するもの:", "Extracting:"),
                          tr("名前を変えて解凍", "Keep both"))}[verb]
        self._choice = None
        self._src = src
        self._dst = dst
        self.setWindowTitle(tr("同じ名前があります", "Name already exists"))
        fit_minimum(self, 560)
        from ui.dialog_util import apply_window_buttons as _awb
        _awb(self)   # r146: ✕ を必ず押せる状態にする

        root = QVBoxLayout(self)
        root.setContentsMargins(dpx(14), dpx(12), dpx(14), dpx(12))
        root.setSpacing(dpx(10))

        name = os.path.basename(dst.rstrip("\\/")) or dst
        head = QLabel(tr("%sに «%%s» が既にあります。どうしますか？",
                         "«%%s» already exists in the %s. What do you want to do?")
                      % _V[0]
                      % name)
        head.setWordWrap(True)
        root.addWidget(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(dpx(10))
        grid.setVerticalSpacing(dpx(4))
        grid.addWidget(QLabel(_V[1]), 0, 0)
        grid.addWidget(QLabel(_info(src) or src), 0, 1)
        grid.addWidget(QLabel(tr("既にあるもの:", "Existing:")), 1, 0)
        grid.addWidget(QLabel(_info(dst) or dst), 1, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        if os.path.isdir(src) and os.path.isdir(dst):
            note = QLabel(tr("※ フォルダ同士の «上書き» は中身を統合します"
                             "（同名ファイルだけ置き換え）",
                             "* Overwriting a folder merges its contents"))
            note.setWordWrap(True)
            note.setObjectName("mfmConflictNote")
            root.addWidget(note)

        self._all = QCheckBox(tr("残りすべてに適用", "Apply to all remaining"))
        if remaining > 0:
            self._all.setText(tr("残りすべてに適用（あと %d 件）",
                                 "Apply to all remaining (%d more)") % remaining)
        else:
            self._all.setVisible(False)
        root.addWidget(self._all)

        btns = QHBoxLayout()
        cancel = QPushButton(tr("中止", "Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        btns.addStretch(1)
        skip = QPushButton(tr("スキップ", "Skip"))
        skip.setAutoDefault(False)
        skip.clicked.connect(lambda: self._pick(self.SKIP))
        btns.addWidget(skip)
        ren = QPushButton(_V[2])
        ren.setAutoDefault(False)
        ren.clicked.connect(lambda: self._pick(self.RENAME))
        btns.addWidget(ren)
        over = QPushButton(tr("上書き", "Replace"))
        over.setDefault(True)
        over.clicked.connect(lambda: self._pick(self.OVERWRITE))
        btns.addWidget(over)
        root.addLayout(btns)

    def _pick(self, choice: str):
        self._choice = choice
        self.accept()

    def choice(self):
        return self._choice

    def apply_to_all(self) -> bool:
        return bool(self._all.isChecked())


def ask_conflicts(parent, pairs, verb="copy"):
    """(元, 先) の並びのうち «先が既にある» ものを 1 件ずつ聞く（r87 → r159 で共通化。
    D&D・貼り付け・解凍が使う）。

    戻り値: None＝中止。{os.path.normcase(元): 決定} の表。
    自分自身の上（元と先が同じ）は聞かない（呼び出し側が連番にする）。
    ダイアログはワーカーから出せないので、実行前にまとめて聞いて決定表にする。"""
    def _same(a, b):
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    pending = [(s, d) for s, d in pairs if os.path.lexists(d) and not _same(s, d)]
    decisions = {}
    sticky = None
    for i, (s, d) in enumerate(pending):
        if sticky is not None:
            decisions[os.path.normcase(s)] = sticky
            continue
        dlg = ConflictDialog(s, d, remaining=len(pending) - i - 1, parent=parent,
                             copy=(verb == "copy"), verb=verb)
        # モーダルのまま（r119 の «止めない» 原則の例外）:
        # 1 件ずつの «上書きするか» を決めないと処理が進まない。
        ok = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if not ok or dlg.choice() is None:
            return None
        decisions[os.path.normcase(s)] = dlg.choice()
        if dlg.apply_to_all():
            sticky = dlg.choice()
    return decisions
