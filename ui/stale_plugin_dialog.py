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
    QWidget, QScrollArea,
)

RUN, SKIP, CANCEL = "run", "skip", "cancel"


def verb_texts(kind):
    return {
        "open": (tr("開く", "Open"), tr("削除せず開く", "Open without removing")),
        "import": (tr("インポート", "Import"), tr("削除せずインポート", "Import without removing")),
        "reference": (tr("リファレンス", "Reference"),
                      tr("削除せずリファレンス", "Reference without removing")),
    }.get(kind, (tr("開く", "Open"), tr("削除せず開く", "Open without removing")))


class StalePluginDialog(QDialog):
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
        head = QLabel(os.path.basename(path))
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        head.setToolTip(tr("この PC に無いプラグインの読み込みの記述が残っています。\n"
                           "残したまま開くと、Maya が «Plug-in … was not found» のエラーを出します。\n%s",
                           "The file still asks for plug-ins this PC does not have.\n"
                           "Maya reports \"Plug-in … was not found\" when it is opened as is.\n%s")
                        % path)
        lay.addWidget(head)
        if preset:
            pl = QLabel(tr("プリセット: %s", "Preset: %s") % preset)
            pl.setEnabled(False)
            pl.setToolTip(tr("削除／残すの登録はこのプリセットに紐づきます",
                             "Remove/keep choices are registered to this preset"))
            lay.addWidget(pl)

        top = list(info.get("top") or [])
        refs = dict(info.get("refs") or {})
        names = top + [n for n in refs if n not in top]
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(4, 2, 4, 2)
        bl.setSpacing(1)
        self.rows = []          # [(名前, QCheckBox)]
        for n in names:
            rule = self.rules.get(n.lower())
            cb = QCheckBox(n if rule is not None else n + "  " + tr("（未判別）", "(undecided)"))
            cb.setProperty("plugin", n)
            cb.setChecked(bool(rule and rule.get("remove")))   # 未登録は OFF
            where = []
            if n in top:
                where.append(tr("このファイル", "This file"))
            paths = refs.get(n) or []
            where += list(paths)             # どのファイル由来かはフルパスで（指示どおり）
            tip = "\n".join(([path] if n in top else []) + paths)
            cb.setToolTip(tip)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(cb)
            src = QLabel(" / ".join(where))
            src.setObjectName("mfmStaleSource")
            src.setToolTip(tip)
            src.setEnabled(False)            # 補助の文字（薄く）
            row.addWidget(src, 1)
            w = QWidget()
            w.setLayout(row)
            bl.addWidget(w)
            self.rows.append((n, cb))
        bl.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(box)
        area.setMinimumSize(420, min(320, 40 + 24 * len(names)))
        lay.addWidget(area, 1)

        ref_files = sorted({p for ps in refs.values() for p in ps})
        self.refs_cb = QCheckBox(tr("参照先も修正", "Also fix references"))
        self.has_refs = bool(ref_files)
        self.refs_cb.setVisible(self.has_refs)
        self.refs_cb.setToolTip(
            tr("参照先のファイルからも、選んだプラグインの記述を消してから%sします:\n",
               "Also remove the selected entries from these referenced files first (%s):\n")
            % verb_texts(kind)[0] + "\n".join(ref_files))
        lay.addWidget(self.refs_cb)
        if not info.get("complete", True):
            more = QLabel(tr("参照先の一部は未確認", "Some references not checked"))
            more.setEnabled(False)
            more.setToolTip(tr("時間の上限で、参照先の一部は調べていません。",
                               "Some references were skipped to stay fast."))
            lay.addWidget(more)

        sel = QHBoxLayout()
        for label, fn in ((tr("全選択", "All"), self.select_all),
                          (tr("全解除", "None"), self.select_none),
                          (tr("選択トグル", "Toggle"), self.toggle)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            sel.addWidget(b)
        sel.addStretch(1)
        lay.addLayout(sel)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.run_btn = QPushButton(tr("実行", "Run"))
        self.run_btn.setDefault(True)
        self.run_btn.setToolTip(tr("選んだプラグインの記述をファイルから消してから%sします",
                                   "Remove the selected entries from the file, then %s")
                                % verb_texts(kind)[0])
        self.run_btn.clicked.connect(self._run)
        self.skip_btn = QPushButton(verb_texts(kind)[1])
        self.skip_btn.clicked.connect(self._skip)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.clicked.connect(self.reject)
        for b in (self.run_btn, self.skip_btn, cancel):
            btns.addWidget(b)
        lay.addLayout(btns)

    # ── 選択 ──
    def select_all(self):
        for _n, cb in self.rows:
            cb.setChecked(True)

    def select_none(self):
        for _n, cb in self.rows:
            cb.setChecked(False)

    def toggle(self):
        for _n, cb in self.rows:
            cb.setChecked(not cb.isChecked())

    def selected(self):
        return [n for n, cb in self.rows if cb.isChecked()]

    def registration(self):
        """(未登録の決定 {名前: 削除か}, 登録と違う決定 {名前: 削除か})"""
        new, changed = {}, {}
        for n, cb in self.rows:
            rule = self.rules.get(n.lower())
            if rule is None:
                new[n] = cb.isChecked()
            elif bool(rule.get("remove")) != cb.isChecked():
                changed[n] = cb.isChecked()
        return new, changed

    # ── 決めた内容 ──
    def plan(self):
        """[(ファイル, [消すプラグイン名])]。何も消さないなら []。"""
        sel = self.selected()
        if not sel:
            return []
        out = []
        top = [n for n in sel if n in (self.info.get("top") or [])]
        if top:
            out.append((self.info["path"], top))
        if self.has_refs and self.refs_cb.isChecked():
            per = {}
            for n in sel:
                for p in (self.info.get("refs") or {}).get(n, []):
                    per.setdefault(p, []).append(n)
            out += sorted(per.items())
        return out

    def _run(self):
        self.choice = RUN if self.plan() else SKIP
        self.accept()

    def _skip(self):
        self.choice = SKIP
        self.accept()
