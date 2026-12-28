"""
Quick-Nav Preset Editor
========================
クイックナビゲーションバーのプリセットを管理するダイアログ。

プリセット = ナビゲーションボタンのリスト
ボタン = { label, path, color(optional, r151) }

操作
----
- プリセットの追加 / 削除 / 複製
- ボタンの追加 / 削除 / 上下移動
- ラベルとパスの編集
- D&D でパスをドロップして追加可能
"""
from core.diag import swallow as _swallow  # r112

import os
from pathlib import Path
from typing import Dict, List, Optional

from core.i18n import tr  # r118
from core.line_icons import face
from core.ui_scale import dpx, fit_minimum, fit_resize, undpx

from core.compat import (
    Qt, Signal, QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QToolButton, QLineEdit, QListWidget, QAbstractItemView,
    QMessageBox, QFileDialog, QInputDialog,
)
from core.compat import QtCore as _QtCore
from core.compat import QtWidgets as _QtWidgets
from core.compat import QColor, QIcon, QPixmap, QPainter, QPen, QBrush, QMenu, QSize
from ui.dialog_util import pick_directory  # r145


# ---------------------------------------------------------------------------
# Nav Item Row Widget
# ---------------------------------------------------------------------------

class NavItemRow(QWidget):
    """Single row: label + path + browse + up/down/delete."""

    remove_requested = Signal(object)
    move_up_requested = Signal(object)
    move_down_requested = Signal(object)
    changed = Signal()

    def __init__(self, item: Dict, parent=None):
        super().__init__(parent)
        self._item = item
        self._build()
        self.setAcceptDrops(True)

    def _build(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(dpx(2), dpx(2), dpx(2), dpx(2))
        layout.setSpacing(dpx(4))

        # Move buttons
        up_btn = QToolButton()
        face(up_btn, "▲")
        up_btn.setFixedSize(dpx(26), dpx(26))
        up_btn.setToolTip(tr("上へ", "Move up"))
        up_btn.clicked.connect(lambda: self.move_up_requested.emit(self))
        layout.addWidget(up_btn)

        down_btn = QToolButton()
        face(down_btn, "▼")
        down_btn.setFixedSize(dpx(26), dpx(26))
        down_btn.setToolTip(tr("下へ", "Move down"))
        down_btn.clicked.connect(lambda: self.move_down_requested.emit(self))
        layout.addWidget(down_btn)

        # r151: ボタンの色（ユーザー指示 2026-11-18）。押すと色を選ぶ。
        self._color_btn = QToolButton()
        self._color_btn.setObjectName("mfmNavColor")
        self._color_btn.setFixedSize(dpx(26), dpx(26))
        self._color_btn.setToolTip(tr("色", "Color"))
        self._color_btn.clicked.connect(self._pick_color)
        layout.addWidget(self._color_btn)
        self._update_color_icon()

        # Label
        layout.addWidget(QLabel(tr("ラベル:", "Label:")))
        self._label_edit = QLineEdit(self._item.get("label", ""))
        self._label_edit.setFixedWidth(dpx(100))
        self._label_edit.setPlaceholderText(tr("ボタン名", "Button name"))
        self._label_edit.textChanged.connect(self._sync)
        layout.addWidget(self._label_edit)

        # Path
        layout.addWidget(QLabel(tr("パス:", "Path:")))
        self._path_edit = QLineEdit(self._item.get("path", ""))
        # r146: URL も登録できる（ボタンを押すとブラウザで開く）
        self._path_edit.setPlaceholderText(
            tr("/path/to/directory または https://…",
               "/path/to/directory or https://..."))
        self._path_edit.textChanged.connect(self._sync)
        layout.addWidget(self._path_edit)

        browse_btn = QToolButton()
        face(browse_btn, "…")
        browse_btn.clicked.connect(self._browse)
        layout.addWidget(browse_btn)

        del_btn = QToolButton()
        face(del_btn, "✕")
        del_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        layout.addWidget(del_btn)

    # ── 色（r151）────────────────────────────────────────────────
    @staticmethod
    def swatch_icon(color: str, size: int = 16) -> QIcon:
        """色見本。色なしは «輪に斜線»。"""
        size = dpx(size)
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        if color:
            p.setPen(QPen(QColor(0, 0, 0, 90), 1))
            p.setBrush(QBrush(QColor(color)))
            p.drawEllipse(1, 1, size - 2, size - 2)
        else:
            p.setPen(QPen(QColor(150, 155, 170), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(2, 2, size - 4, size - 4)
            p.drawLine(4, size - 4, size - 4, 4)
        p.end()
        return QIcon(pm)

    def _update_color_icon(self):
        from core.preset_colors import normalize
        self._color_btn.setIcon(self.swatch_icon(normalize(self._item.get("color", ""))))
        self._color_btn.setIconSize(QSize(dpx(16), dpx(16)))

    def set_color(self, color: str):
        from core.preset_colors import normalize
        c = normalize(color)
        if c:
            self._item["color"] = c
        else:
            self._item.pop("color", None)
        self._update_color_icon()
        self.changed.emit()

    def color_menu(self) -> QMenu:
        """8 色・色なし・その他。テストからも開く。"""
        from core.preset_colors import PALETTE
        m = QMenu(self)
        for c, ja, en in PALETTE:
            a = m.addAction(self.swatch_icon(c), tr(ja, en))
            a.triggered.connect(lambda _=False, c=c: self.set_color(c))
        m.addSeparator()
        a = m.addAction(self.swatch_icon(""), tr("なし", "None"))
        a.triggered.connect(lambda _=False: self.set_color(""))
        a = m.addAction(tr("その他…", "More..."))
        a.triggered.connect(self._custom_color)
        return m

    def _pick_color(self):
        m = self.color_menu()
        gp = self._color_btn.mapToGlobal(self._color_btn.rect().bottomLeft())
        m.exec(gp) if hasattr(m, "exec") else m.exec_(gp)

    def _custom_color(self):
        from core.preset_colors import PALETTE
        cur = QColor(self._item.get("color") or PALETTE[5][0])
        c = _QtWidgets.QColorDialog.getColor(
            cur, self, tr("色", "Color"), _QtWidgets.QColorDialog.DontUseNativeDialog)
        if c.isValid():
            self.set_color(c.name())

    def _browse(self):
        # ネイティブダイアログはシェル拡張の読み込みで mayapy がクラッシュする
        # （r64）。アプリ属性 AA_DontUseNativeDialogs に加え、呼び出し側でも明示。
        d = pick_directory(
            self, tr("ディレクトリを選択", "Select a folder"), self._path_edit.text() or str(Path.home()),
            QFileDialog.ShowDirsOnly | QFileDialog.DontUseNativeDialog)
        if d:
            self._path_edit.setText(d)

    def _sync(self):
        # r151: 色（self._item["color"]）は set_color が持つので、ここでは触らない
        self._item["label"] = self._label_edit.text()
        self._item["path"]  = self._path_edit.text()
        self.changed.emit()

    def get_item(self) -> Dict:
        return self._item

    # Drag-drop: accept folder path from OS or bookmark panel
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            p = urls[0].toLocalFile()
            if not p and urls[0].scheme().lower() in ("http", "https", "ftp"):
                # r146: ブラウザのアドレス欄から引っぱってきた URL
                self._path_edit.setText(urls[0].toString())
                if not self._label_edit.text():
                    self._label_edit.setText(urls[0].host() or urls[0].toString())
            elif os.path.isdir(p):
                self._path_edit.setText(p)
                if not self._label_edit.text():
                    self._label_edit.setText(Path(p).name)
            # r146: パスを読むだけ。OS には «コピー» と答える（元を消させない）
            from ui.browser_util import accept_drop_as_copy
            accept_drop_as_copy(event)
        else:
            event.ignore()


# ---------------------------------------------------------------------------
# Quick-nav Preset Editor Dialog
# ---------------------------------------------------------------------------

class QuickNavPresetEditor(QDialog):

    presets_saved = Signal()

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self._sm = settings_manager
        self._presets: Dict[str, List[Dict]] = {}
        self._current_preset: Optional[str] = None
        self._rows: List[NavItemRow] = []
        # r119: 自動命名はプリセット毎。保存するまでは «下書き» に貯める
        # （プリセットを行き来しても編集が消えないようにするため）。
        self._naming_rows = []
        self._naming_draft: Dict[str, Dict] = {}
        self._stale_draft: Dict[str, Dict] = {}     # r158: 無いプラグインの扱い（プリセット毎）
        self._stale_rows = []
        self._renamed_presets: Dict[str, str] = {}
        self._deleted_presets = set()

        self.setWindowTitle(tr("クイックナビ プリセットエディタ", "Quick Nav Preset Editor"))
        fit_minimum(self, 820, 560)
        from ui.dialog_util import apply_window_buttons as _awb
        _awb(self)   # r146: ✕ を必ず押せる状態にする

        self._build_ui()
        self._disable_auto_default()
        self._load_presets()

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(dpx(8), dpx(8), dpx(8), dpx(8))
        root.setSpacing(dpx(8))

        # ── Left: preset list ─────────────────────────────────────────
        left = QWidget()
        left.setMinimumWidth(dpx(180))
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(dpx(4))

        ll.addWidget(QLabel(tr("プリセット", "Presets")))
        self._preset_list = QListWidget()
        self._preset_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._preset_list.currentRowChanged.connect(self._on_preset_selected)
        ll.addWidget(self._preset_list)

        btn_row = QHBoxLayout()
        new_btn = face(QPushButton(), tr("✚ 新規", "✚ New"))
        new_btn.clicked.connect(self._new_preset)
        btn_row.addWidget(new_btn)
        dup_btn = face(QPushButton(), tr("⧉ 複製", "⧉ Duplicate"))
        dup_btn.clicked.connect(self._duplicate_preset)
        btn_row.addWidget(dup_btn)
        ll.addLayout(btn_row)

        del_btn = face(QPushButton(), tr("🗑 削除", "🗑 Delete"))
        del_btn.clicked.connect(self._delete_preset)
        ll.addWidget(del_btn)

        root.addWidget(left, 0)

        # ── Right: item list ──────────────────────────────────────────
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(dpx(6))

        # Preset name
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(tr("プリセット名:", "Preset name:")))
        self._name_edit = QLineEdit()
        # r63: 名前欄の Enter / フォーカス喪失で «その場で» 改名を反映する。
        # 従来は Enter がダイアログの既定ボタン（保存して閉じる）に流れて閉じて
        # しまい、改名が保存されない／空の新規プリセットだけ残る、が起きた。
        self._name_edit.returnPressed.connect(self._apply_rename)
        self._name_edit.editingFinished.connect(self._apply_rename)
        # r106: 名前欄の Enter は «改名するだけ»。ダイアログの既定ボタンへ
        # 流さない（新規プリセット作成や «保存して閉じる» を誘発しない）。
        self._name_edit.installEventFilter(self)
        name_row.addWidget(self._name_edit)
        rl.addLayout(name_row)

        # r119: プリセット毎に «自動命名» も変えたい、というユーザー指示。
        # ナビゲーションボタンと並べてタブで切り替える。
        from core.compat import QTabWidget
        self._tabs = QTabWidget()
        rl.addWidget(self._tabs, 1)

        nav_tab = QWidget()
        nl = QVBoxLayout(nav_tab)
        nl.setContentsMargins(dpx(6), dpx(6), dpx(6), dpx(6))
        nl.setSpacing(dpx(6))
        self._tabs.addTab(nav_tab, tr("ナビゲーション", "Navigation"))

        nl.addWidget(QLabel(tr("ナビゲーションボタン （上から左ツールバーの順）:",
                               "Navigation buttons (top to bottom = left toolbar order):")))

        # Item container
        self._items_container = QWidget()
        self._items_container.setAcceptDrops(True)
        self._items_layout = QVBoxLayout(self._items_container)
        self._items_layout.setContentsMargins(0, 0, 0, 0)
        self._items_layout.setSpacing(dpx(2))
        self._items_layout.addStretch()

        from core.compat import QScrollArea
        scroll = QScrollArea()
        scroll.setWidget(self._items_container)
        scroll.setWidgetResizable(True)
        scroll.setAcceptDrops(True)
        nl.addWidget(scroll, 1)

        add_item_btn = face(QPushButton(), tr("＋ ボタンを追加", "+ Add button"))
        # clicked(bool) の checked 引数が label に流れ込むのを防ぐ（lambdaで遮断）
        add_item_btn.clicked.connect(lambda _c=False: self._add_item())
        nl.addWidget(add_item_btn)

        # Quick-add standard directories
        quick_row = QHBoxLayout()
        quick_row.addWidget(QLabel(tr("クイック追加:", "Quick add:")))
        for label, path_fn in [
            (tr("ホーム", "Home"), lambda: str(Path.home())),
            (tr("デスクトップ", "Desktop"), lambda: str(Path.home() / "Desktop")),
            (tr("ドキュメント", "Documents"), lambda: str(Path.home() / "Documents")),
        ]:
            btn = QPushButton(label)
            p = path_fn()
            btn.clicked.connect(lambda checked=False, l=label, p=p: self._add_item(label=l, path=p))
            quick_row.addWidget(btn)
        quick_row.addStretch()
        nl.addLayout(quick_row)

        self._tabs.addTab(self._build_naming_tab(),
                          tr("自動命名", "Auto Naming"))
        self._tabs.addTab(self._build_stale_tab(),
                          tr("シーンクリーンアップ", "Scene cleanup"))

        # Buttons
        btn_row2 = QHBoxLayout()
        btn_row2.addStretch()
        cancel_btn = QPushButton(tr("キャンセル", "Cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_row2.addWidget(cancel_btn)

        save_btn = face(QPushButton(), tr("💾 保存して閉じる", "💾 Save and close"), primary=True)
        # 既定ボタンにしない: 名前欄・ラベル欄・パス欄で Enter を押すたびに
        # ダイアログが閉じてしまうため（r63）
        save_btn.setDefault(False)
        save_btn.setAutoDefault(False)
        cancel_btn.setAutoDefault(False)
        save_btn.clicked.connect(self._save_and_close)
        btn_row2.addWidget(save_btn)
        rl.addLayout(btn_row2)

        root.addWidget(right, 1)

    def keyPressEvent(self, event):
        """ダイアログ全体で Enter を握り潰す（r106）。

        プリセット設定の **どこで Enter を押しても** «新しいプリセット» が
        立ち上がっていた（autoDefault ボタンが拾っていた）。ここで止めて、
        各入力欄の returnPressed だけで完結させる。Esc は従来どおり閉じる。"""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        """名前欄の Enter をここで消費する（r106）。"""
        try:
            if obj is self._name_edit and \
                    event.type() == _QtCore.QEvent.KeyPress:
                if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                    self._apply_rename()
                    return True
        except Exception as _e:
            _swallow(_e, "ui/quick_nav_editor.py:281 eventFilter")
        return super().eventFilter(obj, event)

    def _disable_auto_default(self):
        """ダイアログ内の全ボタンの autoDefault を切る（r106）。

        QDialog 内の QPushButton は既定で autoDefault=True。Enter を押すと
        «フォーカス連鎖で最初の autoDefault ボタン» が押されるため、
        プリセット名を直して Enter → 「✚ 新規」が発火して
        «新しいプリセット» ダイアログが開いていた（ユーザー報告 2026-10-01）。
        r63 で保存／キャンセルだけ切っていたが、残りのボタンが拾っていた。
        名前欄の Enter は returnPressed（改名）だけで完結させる。"""
        for b in self.findChildren(QPushButton):
            try:
                b.setAutoDefault(False)
                b.setDefault(False)
            except Exception as _e:
                _swallow(_e, "ui/quick_nav_editor.py:298 _disable_auto_default")

    # ------------------------------------------------------------------
    # Preset management
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 自動命名（プリセット毎。r119）
    #
    # r139: **共通設定へのフォールバックを廃止。**
    # 従来は「このプリセット専用の自動命名を使う」で共通と切り替えていたが、
    # それは «プリセット毎設定を後から足した際の後方互換» であって、
    # ユーザー向けの意図は無かった（指摘 2026-10-08）。規則はフォルダに付くもの
    # として全プリセット横断で解くので、切替の意味が消えた。
    # 残っている旧「共通ルール」は、自前の設定を持たないプリセットを開いた時に
    # 下書きとして持ち込み、保存でそのプリセットのものになる（消失させない）。
    # ------------------------------------------------------------------

    def _build_naming_tab(self):
        from core.compat import QCheckBox, QScrollArea
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(dpx(6), dpx(6), dpx(6), dpx(6))
        lay.setSpacing(dpx(6))

        self._naming_enabled_cb = QCheckBox(
            tr("自動命名を有効にする", "Enable auto naming"))
        self._naming_enabled_cb.setToolTip(tr(
            "ここの規則は、他のプリセットを選んでいても\n"
            "指定したフォルダへ保存する限り効きます。",
            "These rules apply whenever you save into the folder they name,\n"
            "even while another preset is selected."))
        lay.addWidget(self._naming_enabled_cb)

        self._naming_container = QWidget()
        self._naming_layout = QVBoxLayout(self._naming_container)
        self._naming_layout.setContentsMargins(0, 0, 0, 0)
        self._naming_layout.setSpacing(dpx(4))
        # r146（ユーザー報告 2026-10-16「畳んだ時の幅（高さ）がデカすぎる」）:
        # addStretch() は伸び率 0 だったので、余った高さが各規則に配られて
        # 畳んだ規則まで背が高くなっていた。余りは必ずこの stretch へ。
        self._naming_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(self._naming_container)
        scroll.setWidgetResizable(True)
        lay.addWidget(scroll, 1)

        self._naming_add_btn = face(QPushButton(), tr("＋ ルールを追加", "+ Add rule"))
        self._naming_add_btn.setAutoDefault(False)
        self._naming_add_btn.clicked.connect(lambda _c=False: self._add_naming_rule())
        lay.addWidget(self._naming_add_btn)

        self._naming_rows = []
        return w

    def _clear_naming_rows(self):
        for row in list(getattr(self, "_naming_rows", [])):
            row.setParent(None)
            row.deleteLater()
        self._naming_rows = []

    def _add_naming_rule(self, directory="", rule=None):
        from ui.settings_dialog import AutoNamingRuleRow
        row = AutoNamingRuleRow(directory=directory, rule=rule)
        # r146（ユーザー指示）: 既にある規則は **畳んだ状態で並べる**。
        # 1 件が 6 行あるので、数が増えると目的の規則を探せない。見出しに
        # «ルート / 対象階層» を出しているので、畳んでいても見分けられる。
        # «＋ ルールを追加» で作った新しい規則は、すぐ書けるよう開いておく。
        if rule is not None:
            row.set_collapsed(True)
        row.remove_requested.connect(self._remove_naming_rule)
        row.duplicate_requested.connect(self._duplicate_naming_rule)
        self._naming_rows.append(row)
        self._naming_layout.insertWidget(self._naming_layout.count() - 1, row)
        return row

    def _duplicate_naming_rule(self, row):
        """規則を複製してすぐ下に開いた状態で並べる（r146、ユーザー指示 2026-10-16）。"""
        from ui.settings_dialog import AutoNamingRuleRow
        try:
            d, rule = row.get_data()
        except Exception as _e:
            _swallow(_e, "ui/quick_nav_editor.py _duplicate_naming_rule")
            return None
        new = AutoNamingRuleRow(directory=d, rule=rule)
        new.remove_requested.connect(self._remove_naming_rule)
        new.duplicate_requested.connect(self._duplicate_naming_rule)
        i = self._naming_rows.index(row) + 1 if row in self._naming_rows else len(self._naming_rows)
        self._naming_rows.insert(i, new)
        self._naming_layout.insertWidget(self._naming_layout.indexOf(row) + 1, new)
        new.set_collapsed(False)
        return new

    def _remove_naming_rule(self, row):
        if row in self._naming_rows:
            self._naming_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _load_naming_for(self, preset: str):
        """プリセットの自動命名設定を画面へ。未保存の編集は _naming_draft に持つ。"""
        self._clear_naming_rows()
        draft = self._naming_draft.get(preset)
        if draft is None:
            own = self._sm.has_auto_naming_for_preset(preset)
            if own:
                rules = list(self._sm.get_auto_naming_rule_list(preset))
                enabled = self._sm.get_auto_naming_enabled(preset)
            else:
                # r139: 自前の設定が無いプリセットには、廃止した旧「共通ルール」を
                # 下書きとして持ち込む（見えないまま消えるのを防ぐ）。
                rules = list(self._sm.get_auto_naming_rule_list(None) or [])
                enabled = True
            draft = {"enabled": enabled, "rules": rules}
        self._naming_enabled_cb.setChecked(bool(draft["enabled"]))
        # r146: 規則は [(root, rule), ...] の一覧（同じルートに何本でも）
        for d, rule in self._sm._rules_as_list(draft["rules"] or []):
            self._add_naming_rule(d, rule)

    def _collect_naming(self):
        rules = []
        for row in getattr(self, "_naming_rows", []):
            d, rule = row.get_data()
            if d:
                rules.append((d, rule))
        return {"enabled": self._naming_enabled_cb.isChecked(),
                "rules": rules}

    def _stash_naming(self):
        """表示中のプリセットの編集内容を下書きへ退避する。"""
        if self._current_preset and hasattr(self, "_naming_enabled_cb"):
            self._naming_draft[self._current_preset] = self._collect_naming()

    # ── シーンクリーンアップ（r158。ユーザー指示 2026-12-04: 対応内容別のカテゴリで表示）──
    def _build_stale_tab(self):
        from core import cleanup_rules as cr
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(dpx(6), dpx(6), dpx(6), dpx(6))
        lay.setSpacing(dpx(6))
        tip = tr("シーンを開く時の «シーンクリーンアップ» の一覧で保存した判別です。\n"
                 "ここで変えるか解除できます。解除すると、次に見つかった時は «未判別» に戻ります。",
                 "Choices saved from the scene cleanup list when opening scenes.\n"
                 "Change or clear them here. Cleared ones show as undecided next time.")
        # プラグイン
        h1 = QLabel(tr("プラグイン（削除／残す）", "Plug-ins (remove/keep)"))
        f = h1.font()
        f.setBold(True)
        h1.setFont(f)
        h1.setToolTip(tip)
        lay.addWidget(h1)
        self._stale_box = QWidget()
        self._stale_layout = QVBoxLayout(self._stale_box)
        self._stale_layout.setContentsMargins(0, 0, 0, 0)
        self._stale_layout.setSpacing(dpx(2))
        self._stale_layout.addStretch(1)      # 行が少ない時に間が空かないよう、行は上に詰める
        area = _QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self._stale_box)
        lay.addWidget(area, 1)
        # その他の項目（カテゴリごとに 1 行）
        self._cleanup_combos = {}
        for item in cr.ITEMS:
            hd = QLabel(cr.item_title(item))
            hd.setFont(f)
            hd.setToolTip(cr.item_tip(item))
            lay.addWidget(hd)
            row = QHBoxLayout()
            combo = _QtWidgets.QComboBox()
            combo.addItem(tr("未判別（登録なし）", "Undecided (not saved)"), None)
            for v, t in cr.choices(item, True):
                combo.addItem(t, v)
            combo.setToolTip(cr.item_tip(item))
            combo.setObjectName("mfmCleanup_" + item)
            row.addWidget(combo, 1)
            lay.addLayout(row)
            self._cleanup_combos[item] = combo
        return w

    def _clear_stale_rows(self):
        for row in list(getattr(self, "_stale_rows", [])):
            row.setParent(None)
            row.deleteLater()
        self._stale_rows = []

    def _load_stale_for(self, preset: str):
        from core import cleanup_rules as cr
        if not hasattr(self, "_stale_layout"):
            return
        self._clear_stale_rows()
        draft = self._stale_draft.get(preset)
        if draft is None:
            draft = dict(self._sm.get_stale_rules(preset) or {}) \
                if hasattr(self._sm, "get_stale_rules") else {}
        plugs = cr.plugin_rules(draft)
        for key in sorted(plugs, key=lambda k: plugs[k].get("name", k).lower()):
            self._add_stale_row(key, plugs[key])
        cl = cr.cleanup_rules(draft)
        for item, combo in getattr(self, "_cleanup_combos", {}).items():
            i = combo.findData(cl.get(item))
            combo.setCurrentIndex(i if i >= 0 else 0)

    def _add_stale_row(self, key, rule):
        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 0, 0)
        name = QLabel(rule.get("name", key))
        combo = _QtWidgets.QComboBox()
        combo.addItem(tr("削除", "Remove"), True)
        combo.addItem(tr("残す", "Keep"), False)
        combo.setCurrentIndex(0 if rule.get("remove") else 1)
        rm = QPushButton(tr("解除", "Clear"))
        rm.setToolTip(tr("登録を解除（次は未判別）", "Unregister (undecided next time)"))
        rm.clicked.connect(lambda _c=False, r=row: self._remove_stale_row(r))
        hl.addWidget(name, 1)
        hl.addWidget(combo)
        hl.addWidget(rm)
        row.setProperty("stale_key", key)
        row.setProperty("stale_name", rule.get("name", key))
        row._combo = combo
        self._stale_layout.insertWidget(self._stale_layout.count() - 1, row)
        self._stale_rows.append(row)

    def _remove_stale_row(self, row):
        if row in self._stale_rows:
            self._stale_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _collect_stale(self):
        from core import cleanup_rules as cr
        out = {}
        for row in getattr(self, "_stale_rows", []):
            out[row.property("stale_key")] = {"name": row.property("stale_name"),
                                              "remove": bool(row._combo.currentData())}
        cl = {item: combo.currentData() for item, combo in getattr(self, "_cleanup_combos", {}).items()}
        return cr.with_cleanup(out, cl)

    def _stash_stale(self):
        if self._current_preset and hasattr(self, "_stale_layout"):
            self._stale_draft[self._current_preset] = self._collect_stale()

    def _load_presets(self):
        import copy
        raw = self._sm.get_quick_nav_presets()
        self._presets = copy.deepcopy(raw)

        self._preset_list.blockSignals(True)
        self._preset_list.clear()
        for name in sorted(self._presets.keys()):
            self._preset_list.addItem(name)
        self._preset_list.blockSignals(False)

        # Select active preset
        active = self._sm.get("quick_nav_preset", "default")
        items = self._preset_list.findItems(active, Qt.MatchExactly)
        if items:
            self._preset_list.setCurrentItem(items[0])
        elif self._preset_list.count():
            self._preset_list.setCurrentRow(0)

    # ── 窓の作り直しをまたぐ «書きかけ»（ui/relaunch_carry.py）─────────────
    def carry_state(self) -> dict:
        self._sync_current_preset()
        self._stash_naming()
        self._stash_stale()
        return {"presets": self._presets, "cur": self._current_preset,
                "edit_name": self._name_edit.text(), "naming": self._naming_draft,
                "stale": self._stale_draft, "renamed": self._renamed_presets,
                "deleted": self._deleted_presets, "size": (undpx(self.width()), undpx(self.height()))}

    def apply_carry(self, st: dict):
        self._current_preset = None          # 開いた直後の中身を下書きへ退避させない
        self._presets, self._naming_draft, self._stale_draft = st["presets"], st["naming"], st["stale"]
        self._renamed_presets, self._deleted_presets = st["renamed"], st["deleted"]
        self._preset_list.blockSignals(True)
        self._preset_list.clear()
        self._preset_list.addItems(sorted(self._presets))
        names = sorted(self._presets)
        if st["cur"] in names:
            self._preset_list.setCurrentRow(names.index(st["cur"]))
        self._preset_list.blockSignals(False)
        self._on_preset_selected(self._preset_list.currentRow() if st["cur"] in names else -1)
        self._name_edit.setText(st["edit_name"])
        fit_resize(self, *st["size"])

    def _on_preset_selected(self, row: int):
        self._stash_naming()           # r119: 切り替える前に編集内容を退避
        self._stash_stale()            # r158
        if row < 0:
            self._clear_items()
            self._clear_naming_rows()
            self._clear_stale_rows()
            return
        name = self._preset_list.item(row).text()
        self._current_preset = name
        self._name_edit.blockSignals(True)
        self._name_edit.setText(name)
        self._name_edit.blockSignals(False)
        self._populate_items(self._presets.get(name, []))
        self._load_naming_for(name)
        self._load_stale_for(name)

    def _apply_rename(self):
        """名前欄の内容を現在のプリセット名に反映する（辞書とリスト項目の両方）。

        r124: 再入禁止。QLineEdit は Enter で returnPressed と editingFinished を
        «両方» 出し、さらに重複名の警告（モーダル）を出すとフォーカスが外れて
        editingFinished が «警告を出している最中に» 飛ぶ。素のままだと警告が
        二重に出る／同じ改名が二度走る。"""
        if getattr(self, "_renaming", False):
            return
        self._renaming = True
        try:
            self._apply_rename_now()
        finally:
            self._renaming = False

    def _apply_rename_now(self):
        new_name = self._name_edit.text().strip()
        cur = self._current_preset
        if not cur or not new_name or new_name == cur:
            return
        if new_name in self._presets:
            QMessageBox.warning(self, tr("重複", "Duplicate"),
                                tr("同名のプリセットが既に存在します。",
                                   "A preset with that name already exists."))
            self._name_edit.blockSignals(True)
            self._name_edit.setText(cur)
            self._name_edit.blockSignals(False)
            return
        self._presets[new_name] = self._presets.pop(cur)
        if cur in self._naming_draft:      # r119: 自動命名の下書きも改名に追従
            self._naming_draft[new_name] = self._naming_draft.pop(cur)
        if cur in self._stale_draft:       # r158: プラグインの扱いも追従
            self._stale_draft[new_name] = self._stale_draft.pop(cur)
        self._renamed_presets[cur] = new_name
        self._current_preset = new_name
        for it in self._preset_list.findItems(cur, Qt.MatchExactly):
            it.setText(new_name)

    def _new_preset(self):
        name, ok = QInputDialog.getText(self, tr("新しいプリセット", "New Preset"), tr("プリセット名:", "Preset name:"))
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self._presets:
            QMessageBox.warning(self, tr("重複", "Duplicate"),
                                tr("同名のプリセットが既に存在します。",
                                   "A preset with that name already exists."))
            return
        self._presets[name] = []
        self._preset_list.addItem(name)
        items = self._preset_list.findItems(name, Qt.MatchExactly)
        if items:
            self._preset_list.setCurrentItem(items[0])

    def _duplicate_preset(self):
        if not self._current_preset:
            return
        import copy
        new_name = self._current_preset + "_copy"
        self._presets[new_name] = copy.deepcopy(self._presets[self._current_preset])
        self._stash_naming()
        if self._current_preset in self._naming_draft:
            self._naming_draft[new_name] = copy.deepcopy(
                self._naming_draft[self._current_preset])
        self._preset_list.addItem(new_name)
        items = self._preset_list.findItems(new_name, Qt.MatchExactly)
        if items:
            self._preset_list.setCurrentItem(items[0])

    def _delete_preset(self):
        if not self._current_preset:
            return
        ret = QMessageBox.question(self, tr("削除確認", "Confirm Delete"),
                                   tr("「%s」を削除しますか？", "Delete \u201c%s\u201d?")
                                   % self._current_preset,
                                   QMessageBox.Yes | QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        self._naming_draft.pop(self._current_preset, None)
        self._deleted_presets.add(self._current_preset)
        del self._presets[self._current_preset]
        row = self._preset_list.currentRow()
        self._preset_list.takeItem(row)
        self._current_preset = None
        self._clear_items()

    # ------------------------------------------------------------------
    # Item management
    # ------------------------------------------------------------------

    def _populate_items(self, items: List[Dict]):
        self._clear_items()
        import copy
        for item in items:
            self._insert_row(copy.deepcopy(item))

    def _clear_items(self):
        self._rows.clear()
        while self._items_layout.count() > 1:
            w = self._items_layout.takeAt(0).widget()
            if w:
                w.deleteLater()

    def _add_item(self, label: str = "", path: str = ""):
        item = {"label": label, "path": path}
        self._insert_row(item)
        self._sync_current_preset()

    def _insert_row(self, item: Dict):
        row = NavItemRow(item)
        row.remove_requested.connect(self._remove_row)
        row.move_up_requested.connect(self._move_row_up)
        row.move_down_requested.connect(self._move_row_down)
        row.changed.connect(self._sync_current_preset)
        self._rows.append(row)
        self._items_layout.insertWidget(self._items_layout.count() - 1, row)

    def _remove_row(self, row: NavItemRow):
        if row in self._rows:
            self._rows.remove(row)
        self._items_layout.removeWidget(row)
        row.deleteLater()
        self._sync_current_preset()

    def _move_row_up(self, row: NavItemRow):
        idx = self._rows.index(row) if row in self._rows else -1
        if idx <= 0:
            return
        self._rows.insert(idx - 1, self._rows.pop(idx))
        self._items_layout.removeWidget(row)
        self._items_layout.insertWidget(idx - 1, row)
        self._sync_current_preset()

    def _move_row_down(self, row: NavItemRow):
        idx = self._rows.index(row) if row in self._rows else -1
        if idx < 0 or idx >= len(self._rows) - 1:
            return
        self._rows.insert(idx + 1, self._rows.pop(idx))
        self._items_layout.removeWidget(row)
        self._items_layout.insertWidget(idx + 1, row)
        self._sync_current_preset()

    def _sync_current_preset(self):
        if not self._current_preset:
            return
        self._presets[self._current_preset] = [r.get_item() for r in self._rows]

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def _save_and_close(self):
        # 未反映の改名があれば反映（重複なら警告して中断）
        new_name = self._name_edit.text().strip()
        if self._current_preset and new_name and new_name != self._current_preset:
            if new_name in self._presets:
                QMessageBox.warning(self, tr("重複", "Duplicate"),
                                tr("同名のプリセットが既に存在します。",
                                   "A preset with that name already exists."))
                return
            self._apply_rename()

        self._sync_current_preset()
        self._sm.save_quick_nav_presets(self._presets)
        # r119: プリセット毎の自動命名も一緒に保存する
        self._stash_naming()
        self._stash_stale()
        for old_name, new_nm in self._renamed_presets.items():
            self._sm.rename_auto_naming_preset(old_name, new_nm)
            if hasattr(self._sm, "rename_stale_preset"):
                self._sm.rename_stale_preset(old_name, new_nm)
        if hasattr(self._sm, "save_stale_rules"):
            for gone in self._deleted_presets:
                if gone not in self._presets:
                    self._sm.save_stale_rules(gone, {})
            for name, draft in self._stale_draft.items():
                if name in self._presets:
                    self._sm.save_stale_rules(name, draft)
        for gone in self._deleted_presets:
            if gone not in self._presets:
                self._sm.clear_auto_naming_for_preset(gone)
        touched = False
        for name, draft in self._naming_draft.items():
            if name not in self._presets:
                continue
            # r139: 切替を廃止したので、各プリセットは常に自前の規則を持つ。
            self._sm.save_auto_naming_for_preset(
                name, draft.get("rules") or {},
                enabled=bool(draft.get("enabled", True)))
            touched = True
        if touched and self._sm.get_auto_naming_rules(None):
            # 旧「共通ルール」はプリセットへ引き継がれたので空にする。
            # （残したままだと、見えない規則がいつまでも効き続ける）
            self._sm.save_auto_naming_rules({})
        self.presets_saved.emit()
        self.accept()
