"""設定 › 右クリック（ユーザー）タブ（2026-12-16 ユーザー指示）。

拡張子・メニュー名・実行先・Python を登録する。右クリックの «ユーザー» の下に出る。
説明は文章で並べず、各欄のツールチップに置く（UI 方針: 単語だけ）。"""
from core.i18n import tr
from core.line_icons import face
from core.ui_scale import dpx
from core import user_menus as um
from core.compat import (
    Qt, QWidget, QHBoxLayout, QVBoxLayout, QFormLayout, QListWidget, QToolButton,
    QLineEdit, QComboBox, QPlainTextEdit,
)


class UserMenuTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._cur = -1
        root = QHBoxLayout(self)
        root.setContentsMargins(dpx(6), dpx(6), dpx(6), dpx(6))
        root.setSpacing(dpx(6))

        left = QVBoxLayout()
        left.setSpacing(dpx(4))
        self._list = QListWidget()
        self._list.setMinimumWidth(dpx(120))
        self._list.setMaximumWidth(dpx(200))
        self._list.currentRowChanged.connect(self._on_row)
        left.addWidget(self._list, 1)
        bar = QHBoxLayout()
        bar.setSpacing(dpx(2))
        self._add_btn = self._tool("＋", tr("追加", "Add"), self._add)
        self._dup_btn = self._tool("⧉", tr("複製", "Duplicate"), self._dup)
        self._up_btn = self._tool("▲", tr("上へ", "Move up"), lambda: self._move(-1))
        self._down_btn = self._tool("▼", tr("下へ", "Move down"), lambda: self._move(1))
        self._del_btn = self._tool("🗑", tr("削除", "Remove"), self._remove)
        for b in (self._add_btn, self._dup_btn, self._up_btn, self._down_btn, self._del_btn):
            bar.addWidget(b)
        bar.addStretch()
        left.addLayout(bar)
        root.addLayout(left)

        form = QFormLayout()
        form.setSpacing(dpx(6))
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._name = QLineEdit()
        self._name.setToolTip(tr("右クリック › ユーザー の下に出る名前",
                                 "Name shown under right-click › User"))
        self._exts = QLineEdit()
        self._exts.setPlaceholderText(".sgt .ma")
        self._exts.setToolTip(tr("対象の拡張子。空白かカンマで区切る。* はすべてのファイル",
                                 "Target extensions, separated by spaces or commas. * = all files"))
        self._target = QComboBox()
        self._target.addItem("Maya", "maya")
        self._target.addItem("Manager", "manager")
        self._target.setToolTip(tr("Maya: 接続中の Maya で実行\nManager: この Manager の中で実行",
                                   "Maya: run in the connected Maya\nManager: run inside this Manager"))
        self._script = QPlainTextEdit()
        self._script.setPlaceholderText("print(PATH)")
        f = self._script.font()
        f.setFamilies(["Consolas", "Courier New", "monospace"])
        self._script.setFont(f)
        self._script.setToolTip(tr("Python。PATH = 選んだファイル（1 件目のフルパス）、PATHS = 選んだ全ファイルの list",
                                   "Python. PATH = the selected file (first, full path), PATHS = list of all selected files"))
        form.addRow(tr("名前", "Name"), self._name)
        form.addRow(tr("拡張子", "Extensions"), self._exts)
        form.addRow(tr("実行先", "Run in"), self._target)
        form.addRow("Python", self._script)
        root.addLayout(form, 1)
        for w in (self._name, self._exts):
            w.textEdited.connect(self._store)
        self._target.currentIndexChanged.connect(lambda _i: self._store())
        self._script.textChanged.connect(self._store)
        self._sync_enabled()

    @staticmethod
    def _tool(text, tip, cb):
        b = QToolButton()
        face(b, text)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.clicked.connect(cb)
        return b

    # ── 値 ──
    def set_items(self, items):
        self._items = [dict(i) for i in items]
        self._list.blockSignals(True)
        self._list.clear()
        for i in self._items:
            self._list.addItem(i["name"])
        self._list.blockSignals(False)
        self._cur = -1
        self._list.setCurrentRow(0 if self._items else -1)
        if not self._items:
            self._show(None)
        self._sync_enabled()

    def get_items(self):
        out = []
        for i in self._items:
            name = (i.get("name") or "").strip()
            if name:
                out.append({"name": name, "exts": um.normalize_exts(" ".join(i.get("exts") or [])),
                            "target": i.get("target", "maya"), "script": i.get("script", "")})
        return out

    # ── 操作 ──
    def _on_row(self, row):
        self._cur = row
        self._show(self._items[row] if 0 <= row < len(self._items) else None)
        self._sync_enabled()

    def _show(self, it):
        for w in (self._name, self._exts, self._target, self._script):
            w.blockSignals(True)
        self._name.setText(it["name"] if it else "")
        self._exts.setText(" ".join(it["exts"]) if it else "")
        self._target.setCurrentIndex(max(0, self._target.findData(it["target"] if it else "maya")))
        self._script.setPlainText(it["script"] if it else "")
        for w in (self._name, self._exts, self._target, self._script):
            w.blockSignals(False)

    def _store(self, *_a):
        if not (0 <= self._cur < len(self._items)):
            return
        it = self._items[self._cur]
        it["name"] = self._name.text()
        it["exts"] = um.normalize_exts(self._exts.text())
        it["target"] = self._target.currentData() or "maya"
        it["script"] = self._script.toPlainText()
        item = self._list.item(self._cur)
        if item is not None:
            item.setText(it["name"] or tr("（名前なし）", "(no name)"))

    def _add(self):
        self._items.append({"name": tr("新しいメニュー", "New menu"), "exts": [], "target": "maya", "script": ""})
        self._list.addItem(self._items[-1]["name"])
        self._list.setCurrentRow(len(self._items) - 1)
        self._name.setFocus()
        self._name.selectAll()

    def _dup(self):
        if 0 <= self._cur < len(self._items):
            it = dict(self._items[self._cur])
            it["name"] = tr("%s のコピー", "%s copy") % it["name"]
            self._items.insert(self._cur + 1, it)
            self._list.insertItem(self._cur + 1, it["name"])
            self._list.setCurrentRow(self._cur + 1)

    def _move(self, d):
        i = self._cur
        j = i + d
        if 0 <= i < len(self._items) and 0 <= j < len(self._items):
            self._items[i], self._items[j] = self._items[j], self._items[i]
            a, b = self._list.item(i).text(), self._list.item(j).text()
            self._list.item(i).setText(b)
            self._list.item(j).setText(a)
            self._list.setCurrentRow(j)

    def _remove(self):
        i = self._cur
        if 0 <= i < len(self._items):
            del self._items[i]
            self._list.takeItem(i)
            self._list.setCurrentRow(min(i, len(self._items) - 1))
            if not self._items:
                self._show(None)
        self._sync_enabled()

    def _sync_enabled(self):
        on = 0 <= self._cur < len(self._items)
        for w in (self._name, self._exts, self._target, self._script, self._dup_btn,
                  self._up_btn, self._down_btn, self._del_btn):
            w.setEnabled(on)
