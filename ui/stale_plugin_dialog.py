# -*- coding: utf-8 -*-
"""«この PC に無いプラグイン» の一覧と、記述を消すかの確認（r158）。

ユーザー指示 2026-12-02:
  全選択・全解除・選択トグルのボタンと実行ボタン。
  «実行»        選んだプラグインの読み込みの記述を削除（何も選ばれていなければ
                «削除せず開く» と同じ）
  «削除せず開く» 何を選んでいても、シーンに何もせずに開く
  «キャンセル»   開くのをやめる
  参照先にも書かれている時は、どのファイル由来かをフルパスで出す。参照先の修正も
  行うかを問う。
  （追加の指示）各プラグインを «削除／残す» としてプリセットに登録できる。登録済みは
  その通りに ON/OFF を付けて出し、未登録は «未判別» と明示して既定は OFF。
"""
import os

from core.i18n import tr
from ui.dialog_util import apply_window_buttons
from core.compat import (
    Qt, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
    QWidget, QToolButton, QFrame,
)
from core.compat import QtWidgets as _QtW

RUN, SKIP, CANCEL = "run", "skip", "cancel"


def verb_texts(kind):
    return {
        "open": (tr("開く", "Open"), tr("削除せず開く", "Open without removing")),
        "import": (tr("インポート", "Import"), tr("削除せずインポート", "Import without removing")),
        "reference": (tr("リファレンス", "Reference"),
                      tr("削除せずリファレンス", "Reference without removing")),
    }.get(kind, (tr("開く", "Open"), tr("削除せず開く", "Open without removing")))


def _sel_icon(kind, size=18):
    """選択ボタンの絵（全選択＝チェック入りの箱／全解除＝空の箱／トグル＝半分の箱）。"""
    from core.compat import QPixmap, QPainter, QPen, QColor, QIcon, QBrush
    from core.theme_engine import qss_vars
    col = QColor(qss_vars()["on_surface"])
    pm = QPixmap(size, size)
    pm.fill(QColor(0, 0, 0, 0))
    pt = QPainter(pm)
    try:
        pt.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(col)
        pen.setWidthF(1.6)
        pt.setPen(pen)
        m = 3
        r = size - 2 * m
        pt.drawRoundedRect(m, m, r, r, 3, 3)
        if kind == "all":
            pen.setWidthF(2.0)
            pt.setPen(pen)
            pt.drawLine(int(m + r * 0.22), int(m + r * 0.55), int(m + r * 0.42), int(m + r * 0.75))
            pt.drawLine(int(m + r * 0.42), int(m + r * 0.75), int(m + r * 0.80), int(m + r * 0.28))
        elif kind == "toggle":
            pt.setBrush(QBrush(col))
            from core.compat import QtCore as _QC, QtGui as _QG
            pt.drawPolygon(_QG.QPolygonF([_QC.QPointF(x, y)
                                          for x, y in ((m, m + r), (m + r, m), (m + r, m + r))]))
    finally:
        pt.end()
    return QIcon(pm)


class StalePluginDialog(QDialog):
    """開くファイルの一覧と、参照先の一覧（別の枠・ファイルごと）。

    ユーザー指示 2026-12-02（実機の確認から）:
      * 選択のボタンは各スイッチの直上に置く
      * «このファイル» の言葉は不要（一番上にファイル名があれば分かる）
      * 参照先は枠を分け、«参照先も修正» はその枠の直上。OFF なら参照先の一覧は操作不能
      * 参照先の見出しは «ファイル名・namespace・フルパス»
      * 全選択などで窓が勝手に広がらないこと（下に出していた «書き換えるファイル» の行が
        伸びて広げていた。役目が分からないとの指摘もあり、行ごと無くした）"""

    def __init__(self, info, kind="open", parent=None, rules=None, preset=""):
        super().__init__(parent)
        self.info = info
        self.rules = {k.lower(): v for k, v in (rules or {}).items()}
        self.preset = preset
        self.choice = CANCEL
        self.setWindowTitle(tr("Maya File Manager — 見つからないプラグイン",
                               "Maya File Manager — Missing plug-ins"))
        self.setObjectName("mfmStalePlugins")
        apply_window_buttons(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        path = info["path"]
        top = list(info.get("top") or [])
        refs = dict(info.get("refs") or {})
        ns = dict(info.get("ref_ns") or {})
        per_ref = {}
        for n, ps in refs.items():
            for p in ps:
                per_ref.setdefault(p, [])
                if n not in per_ref[p]:
                    per_ref[p].append(n)
        self.ref_files = list(per_ref.keys())
        self.rows = []                       # [(名前, QCheckBox, ファイル)]
        self._groups = {}                    # ファイル → [QCheckBox]

        # ── 開くファイル ──
        mine = QFrame()
        mine.setObjectName("mfmStaleMine")
        mine.setFrameShape(QFrame.StyledPanel)
        ml = QVBoxLayout(mine)
        ml.setContentsMargins(8, 6, 8, 6)
        ml.addLayout(self._file_head(os.path.basename(path), None, path))
        ml.addWidget(self._group_body(path, top))
        lay.addWidget(mine, 1 if not self.ref_files else 2)

        # ── 参照先（別の枠。直上に «参照先も修正»）──
        self.has_refs = bool(self.ref_files)
        self.refs_cb = QCheckBox(tr("参照先も修正", "Also fix references"))
        self.refs_cb.setToolTip(tr("ON の間だけ、下の参照先の一覧を操作でき、ON の記述を参照先のファイルからも消します",
                                   "Only while on, the reference list below is active and its ON entries are removed"))
        self.refs_frame = QFrame()
        self.refs_frame.setObjectName("mfmStaleRefs")
        self.refs_frame.setFrameShape(QFrame.StyledPanel)
        if self.has_refs:
            lay.addWidget(self.refs_cb)
            rl = QVBoxLayout(self.refs_frame)
            rl.setContentsMargins(8, 6, 8, 6)
            inner = QWidget()
            il = QVBoxLayout(inner)
            il.setContentsMargins(0, 0, 0, 0)
            il.setSpacing(10)
            for p in self.ref_files:
                sub = QFrame()
                sub.setObjectName("mfmStaleRefFile")
                sl = QVBoxLayout(sub)
                sl.setContentsMargins(0, 0, 0, 0)
                sl.setSpacing(2)
                sl.addLayout(self._file_head(os.path.basename(p), ", ".join(ns.get(p) or []) or "-", p))
                sl.addWidget(self._group_body(p, per_ref[p], scroll=False))
                il.addWidget(sub)
            il.addStretch(1)
            area = _QtW.QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(inner)
            area.setMinimumHeight(180)
            rl.addWidget(area)
            lay.addWidget(self.refs_frame, 3)
            self.refs_cb.toggled.connect(self.refs_frame.setEnabled)
            self.refs_frame.setEnabled(False)          # 既定は OFF（操作不能）
        else:
            self.refs_cb.setVisible(False)
            self.refs_frame.setVisible(False)

        if not info.get("complete", True):
            more = QLabel(tr("参照先の一部は未確認", "Some references not checked"))
            more.setEnabled(False)
            more.setToolTip(tr("時間の上限で、参照先の一部は調べていません。",
                               "Some references were skipped to stay fast."))
            lay.addWidget(more)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.run_btn = QPushButton(tr("実行", "Run"))
        self.run_btn.setDefault(True)
        self.run_btn.setToolTip(tr("ON にした記述をファイルから消してから%sします",
                                   "Remove the entries switched ON, then %s")
                                % verb_texts(kind)[0])
        self.run_btn.clicked.connect(self._run)
        self.skip_btn = QPushButton(verb_texts(kind)[1])
        self.skip_btn.clicked.connect(self._skip)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.clicked.connect(self.reject)
        for b in (self.run_btn, self.skip_btn, cancel):
            btns.addWidget(b)
        lay.addLayout(btns)
        self.setMinimumWidth(620)
        self.resize(720, 600 if self.has_refs else 400)

    # ── 部品 ──
    def _file_head(self, fname, nspace, fpath):
        """見出し: ファイル名（太字）・namespace（参照先だけ）・フルパス（薄く）。"""
        hl = QHBoxLayout()
        hl.setContentsMargins(0, 0, 0, 2)
        hl.setSpacing(10)
        name = QLabel(fname)
        fn = name.font()
        fn.setBold(True)
        name.setFont(fn)
        hl.addWidget(name)
        if nspace is not None:
            nsl = QLabel(nspace)
            nsl.setToolTip("namespace")
            hl.addWidget(nsl)
        full = QLabel(fpath)
        full.setEnabled(False)
        full.setToolTip(fpath)
        full.setTextInteractionFlags(Qt.TextSelectableByMouse)
        full.setSizePolicy(_QtW.QSizePolicy.Ignored, _QtW.QSizePolicy.Preferred)
        full.setMinimumWidth(40)
        hl.addWidget(full, 1)
        return hl

    def _group_body(self, fpath, names, scroll=True):
        """選択ボタン（スイッチの直上）＋ 行（スイッチ・プラグイン・登録）。"""
        body = QWidget()
        g = _QtW.QGridLayout(body)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(2)
        sel = QHBoxLayout()
        sel.setContentsMargins(0, 0, 0, 0)
        sel.setSpacing(0)
        for kind_, tip in (("all", tr("全選択", "Select all")),
                           ("none", tr("全解除", "Clear all")),
                           ("toggle", tr("選択トグル", "Invert selection"))):
            b = QToolButton()
            b.setIcon(_sel_icon(kind_, 16))
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(lambda _c=False, k=kind_, fp=fpath: self._apply_sel(k, fp))
            sel.addWidget(b)
        sel.addStretch(1)
        g.addLayout(sel, 0, 0, 1, 2)
        hdr = QLabel(tr("登録", "Saved"))
        hdr.setEnabled(False)
        hdr.setToolTip(tr("プリセットに登録した扱い（未判別＝まだ登録していない）",
                          "Saved choice for the preset (undecided = not saved yet)"))
        g.addWidget(hdr, 0, 2)
        self._groups[fpath] = []
        for r, n in enumerate(names, start=1):
            rule = self.rules.get(n.lower())
            cb = QCheckBox(n)
            cb.setChecked(bool(rule and rule.get("remove")))      # 未登録は OFF
            g.addWidget(cb, r, 0, 1, 2)
            st = QLabel(tr("未判別", "Undecided") if rule is None else
                        tr("削除", "Remove") if rule.get("remove") else tr("残す", "Keep"))
            g.addWidget(st, r, 2)
            self.rows.append((n, cb, fpath))
            self._groups[fpath].append(cb)
        g.setColumnStretch(1, 1)
        if not scroll:
            return body
        area = _QtW.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(body)
        # 8 行までは隠れずに見える高さ（それ以上はこの枠の中でスクロール）
        area.setMinimumHeight(min(len(names), 8) * 26 + 34)
        return area

    def _apply_sel(self, kind_, fpath):
        cbs = [cb for _n, cb, _p in self.rows] if fpath is None else self._groups.get(fpath, [])
        for cb in cbs:
            cb.setChecked(True if kind_ == "all" else False if kind_ == "none"
                          else not cb.isChecked())

    # ── 選択 ──
    def select_all(self):
        self._apply_sel("all", None)

    def select_none(self):
        self._apply_sel("none", None)

    def toggle(self):
        self._apply_sel("toggle", None)

    def selected(self):
        return sorted({n for n, cb, _p in self.rows if cb.isChecked()})

    def switch(self, name, fpath=None):
        """name の行の QCheckBox（fpath を省くと最初の行）。テスト・操作用。"""
        for n, cb, p in self.rows:
            if n == name and (fpath is None or os.path.normcase(p) == os.path.normcase(fpath)):
                return cb
        return None

    def registration(self):
        """(未登録の決定 {名前: 削除か}, 登録と違う決定 {名前: 削除か})。
        同じプラグインが複数のファイルにある時は、«このファイル» の行を優先する。"""
        first = {}
        for n, cb, _p in self.rows:
            first.setdefault(n, cb.isChecked())
        new, changed = {}, {}
        for n, on in first.items():
            rule = self.rules.get(n.lower())
            if rule is None:
                new[n] = on
            elif bool(rule.get("remove")) != on:
                changed[n] = on
        return new, changed

    # ── 決めた内容 ──
    def plan(self):
        """[(ファイル, [消すプラグイン名])]。参照先は «参照先も修正» が ON の時だけ。"""
        out = []
        path = self.info["path"]
        mine = [n for n, cb, p in self.rows if p == path and cb.isChecked()]
        if mine:
            out.append((path, mine))
        if getattr(self, "has_refs", False) and getattr(self, "refs_cb", None) is not None \
                and self.refs_cb.isChecked():
            for f in self.ref_files:
                names = [n for n, cb, p in self.rows if p == f and cb.isChecked()]
                if names:
                    out.append((f, names))
        return out

    def _run(self):
        self.choice = RUN if self.plan() else SKIP
        self.accept()

    def _skip(self):
        self.choice = SKIP
        self.accept()
