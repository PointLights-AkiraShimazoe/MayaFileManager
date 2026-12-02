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
    QWidget, QToolButton,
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
    """«このファイル» と «参照先»（ファイルごと）に分けて、プラグインを並べる。

    ユーザー指示 2026-12-02:
      一覧をそのファイル自体・参照先というカテゴリに分け、参照先はリファレンスごとに
      サブカテゴリにする。選択ボタンは各ファイルごとにも付ける。既定の ON/OFF は全部に
      出るが、参照先のカテゴリは «参照先も修正» が OFF ならスイッチに関係なく扱わない。
      参照先の見出しは «ファイル名・namespace・フルパス» の順。"""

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
        lay.setSpacing(6)

        path = info["path"]
        top = list(info.get("top") or [])
        refs = dict(info.get("refs") or {})
        ns = dict(info.get("ref_ns") or {})
        per_ref = {}                         # 参照先のファイル → [プラグイン名]
        for n, ps in refs.items():
            for p in ps:
                per_ref.setdefault(p, [])
                if n not in per_ref[p]:
                    per_ref[p].append(n)
        self.ref_files = list(per_ref.keys())
        self.rows = []                       # [(名前, QCheckBox, ファイル)]
        self._groups = {}                    # ファイル → [QCheckBox]

        # 全体の選択ボタン（アイコン・一覧の上）
        top_row = QHBoxLayout()
        title = QLabel(os.path.basename(path))
        f = title.font()
        f.setBold(True)
        title.setFont(f)
        title.setToolTip(tr("この PC に無いプラグインの読み込みの記述です。\n"
                            "残したまま開くと Maya が «Plug-in … was not found» を出します。",
                            "Entries asking for plug-ins this PC does not have.\n"
                            "Maya reports \"Plug-in … was not found\" if they stay."))
        top_row.addWidget(title)
        top_row.addStretch(1)
        top_row.addLayout(self._sel_buttons(None))
        lay.addLayout(top_row)

        self.tree = tree = _QtW.QTreeWidget()
        tree.setObjectName("mfmStaleTree")
        tree.setColumnCount(3)
        tree.setHeaderLabels([tr("削除", "Remove"), tr("プラグイン", "Plug-in"),
                              tr("登録", "Saved")])
        tree.headerItem().setToolTip(0, tr("ON の記述をファイルから消します",
                                           "ON entries are removed from the file"))
        tree.headerItem().setToolTip(2, tr("プリセットに登録した扱い（未判別＝まだ登録していない）",
                                           "Saved choice for the preset (undecided = not saved yet)"))
        tree.setRootIsDecorated(True)
        tree.setSelectionMode(_QtW.QAbstractItemView.NoSelection)
        tree.setUniformRowHeights(True)

        # このファイル
        g_top = self._group_item(tree, None, tr("このファイル", "This file"),
                                 os.path.basename(path), "", path, path)
        for n in top:
            self._plugin_row(g_top, n, path)
        # 参照先（ファイルごと）
        self._ref_root = None
        if self.ref_files:
            self._ref_root = _QtW.QTreeWidgetItem(tree)
            self._ref_root.setFirstColumnSpanned(True)
            self._ref_root.setText(0, tr("参照先", "References"))
            rf = self._ref_root.font(0)
            rf.setBold(True)
            self._ref_root.setFont(0, rf)
            self._ref_root.setToolTip(0, tr("«参照先も修正» が OFF の間は、ここのスイッチは使いません",
                                            "Ignored while \"Also fix references\" is off"))
            for p in self.ref_files:
                g = self._group_item(tree, self._ref_root, None, os.path.basename(p),
                                     ", ".join(ns.get(p) or []), p, p)
                for n in per_ref[p]:
                    self._plugin_row(g, n, p)
        tree.expandAll()
        # 参照先のプラグインは 3 段目なので、字下げの分だけ 1 列目を広げる
        # （狭いとスイッチが隠れる）
        tree.setColumnWidth(0, tree.indentation() * 3 + 30)
        tree.resizeColumnToContents(2)
        tree.setColumnWidth(1, max(220, tree.columnWidth(1)))
        tree.setMinimumSize(640, min(460, 60 + 26 * (len(self.rows) + len(self.ref_files) + 2)))
        lay.addWidget(tree, 1)

        self.has_refs = bool(self.ref_files)
        self.refs_cb = QCheckBox(tr("参照先も修正", "Also fix references"))
        self.refs_cb.setVisible(self.has_refs)
        self.refs_cb.setToolTip(tr("ON の間だけ、«参照先» のスイッチが ON の記述を参照先のファイルからも消します",
                                   "Only while on, ON entries under References are removed from those files"))
        lay.addWidget(self.refs_cb)
        self.plan_label = QLabel()
        self.plan_label.setObjectName("mfmStalePlan")
        self.plan_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.plan_label)
        for _n, cb, _p in self.rows:
            cb.toggled.connect(lambda *_a: self._update_plan_label())
        self.refs_cb.toggled.connect(lambda *_a: self._update_plan_label())
        self._update_plan_label()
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

    # ── 部品 ──
    def _sel_buttons(self, fpath):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for kind_, tip in (("all", tr("全選択", "Select all")),
                           ("none", tr("全解除", "Clear all")),
                           ("toggle", tr("選択トグル", "Invert selection"))):
            b = QToolButton()
            b.setIcon(_sel_icon(kind_, 16))
            b.setToolTip(tip if fpath is None else
                         tip + "  (" + os.path.basename(fpath) + ")")
            b.setAutoRaise(True)
            b.clicked.connect(lambda _c=False, k=kind_, fp=fpath: self._apply_sel(k, fp))
            row.addWidget(b)
        return row

    def _group_item(self, tree, parent, label, fname, nspace, fpath, key):
        it = _QtW.QTreeWidgetItem(parent if parent is not None else tree)
        it.setFirstColumnSpanned(True)
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(2, 0, 2, 0)
        hl.setSpacing(10)
        if label:
            lb = QLabel(label)
            fb = lb.font()
            fb.setBold(True)
            lb.setFont(fb)
            hl.addWidget(lb)
        name = QLabel(fname)
        fn = name.font()
        fn.setBold(True)
        name.setFont(fn)
        hl.addWidget(name)
        if parent is not None:                       # 参照先: ファイル名・namespace・フルパス
            nsl = QLabel(nspace or "-")
            nsl.setToolTip(tr("namespace", "namespace"))
            hl.addWidget(nsl)
        full = QLabel(fpath)
        full.setEnabled(False)                       # 補助の文字（薄く）
        full.setTextInteractionFlags(Qt.TextSelectableByMouse)
        full.setToolTip(fpath)
        # 長いパスでも右端の選択ボタンを押し出さない（はみ出す分は欄の中で切れる）
        full.setSizePolicy(_QtW.QSizePolicy.Ignored, _QtW.QSizePolicy.Preferred)
        full.setMinimumWidth(40)
        hl.addWidget(full, 1)
        hl.addLayout(self._sel_buttons(key))
        tree.setItemWidget(it, 0, w)
        self._groups[key] = []
        return it

    def _plugin_row(self, group, name, fpath):
        it = _QtW.QTreeWidgetItem(group)
        rule = self.rules.get(name.lower())
        cb = QCheckBox()
        cb.setChecked(bool(rule and rule.get("remove")))      # 未登録は OFF
        self.tree.setItemWidget(it, 0, cb)
        it.setText(1, name)
        it.setText(2, tr("未判別", "Undecided") if rule is None else
                   tr("削除", "Remove") if rule.get("remove") else tr("残す", "Keep"))
        it.setToolTip(1, fpath)
        self.rows.append((name, cb, fpath))
        self._groups[fpath].append(cb)
        return cb

    def _apply_sel(self, kind_, fpath):
        cbs = [cb for _n, cb, _p in self.rows] if fpath is None else self._groups.get(fpath, [])
        for cb in cbs:
            cb.setChecked(True if kind_ == "all" else False if kind_ == "none"
                          else not cb.isChecked())

    def _update_plan_label(self):
        plan = self.plan()
        if not plan:
            self.plan_label.setText(tr("書き換えるファイル: なし", "Files to rewrite: none"))
            return
        lines = [tr("書き換えるファイル:", "Files to rewrite:")]
        for p, names in plan:
            lines.append("  %s  （%s）" % (p, ", ".join(names)))
        self.plan_label.setText("\n".join(lines))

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
