"""
Bookmark Panel
==============
QTreeWidget-based panel showing the bookmark tree.

Features
--------
* Folder / directory / file nodes with icons
* Drag-and-drop reorder (within the tree)
* Hover shows full path in tooltip
* Context menu: navigate, open, import, reference, rename, remove, set color
* Accepts drops from the browser panel (file paths → add bookmark)
* Emits navigate_requested(path) for the browser to pick up
"""
from core.diag import swallow as _swallow  # r112
from core.i18n import tr
from core.line_icons import face
from core.own_theme import qss_vars
from core.ui_scale import dpx
from ui.dcc_header import glyph_icon  # r142: アイコン列を揃える

from pathlib import Path
from typing import List, Optional

from core.compat import (
    Qt, Signal,
    QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QToolButton, QLineEdit,
    QTreeWidget, QTreeWidgetItem, QAbstractItemView,
    QMenu, QInputDialog, QMessageBox,
    QColor, QFont, QSize, QSizePolicy, QPixmap, QPainter,
    QPoint
)
from core.bookmark_manager import BookmarkManager, BookmarkNode


# ---------------------------------------------------------------------------
# Item roles
# ---------------------------------------------------------------------------

ROLE_ID   = Qt.UserRole
ROLE_TYPE = Qt.UserRole + 1
ROLE_PATH = Qt.UserRole + 2

ICON_FOLDER = "📁"
ICON_DIR    = "🗂"
ICON_FILE   = "📄"
ICON_MAYA   = "🎬"


def _icon_for(node: BookmarkNode) -> str:
    btype = node.get("type", "generic")
    if btype == "folder":
        return ICON_FOLDER
    path = node.get("path", "")
    ext = Path(path).suffix.lower()
    if ext in (".ma", ".mb"):
        return ICON_MAYA
    if btype == "directory":
        return ICON_DIR
    return ICON_FILE


def _make_text_icon(text: str, color: str = None) -> QPixmap:
    if color is None:
        color = qss_vars()["on_surface_dim"]
    from core.line_icons import GLYPHS, pixmap
    return pixmap(GLYPHS[text], dpx(16), color, 2.0)


# ---------------------------------------------------------------------------
# Bookmark Tree Widget
# ---------------------------------------------------------------------------

class BookmarkTree(QTreeWidget):
    """Internal tree with custom drag-and-drop."""

    item_dropped = Signal(str, str, str)  # moved_id, new_parent_id, before_id
    external_paths_dropped = Signal(list)  # file/dir paths dropped from outside

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(1)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setIconSize(QSize(dpx(18), dpx(18)))

    def dropEvent(self, event):
        md = event.mimeData()
        # 外部(ブラウザ/OS)からのファイル・フォルダのドロップ → ブックマーク追加
        if md.hasUrls() and event.source() is not self:
            paths = [u.toLocalFile() for u in md.urls() if u.toLocalFile()]
            if paths:
                self.external_paths_dropped.emit(paths)
                # r146: ブックマークはファイルを «受け取らない»。移動と答えると
                # Explorer が元ファイルを消す（accept_drop_as_copy 参照）。
                from ui.browser_util import accept_drop_as_copy
                accept_drop_as_copy(event)
                return
        dragged_item = self.currentItem()
        if dragged_item is None:
            event.ignore()
            return

        target_item = self.itemAt(event.pos())
        drop_indicator = self.dropIndicatorPosition()

        dragged_id = dragged_item.data(0, ROLE_ID)
        parent_id = None
        before_id = None

        if target_item:
            target_id = target_item.data(0, ROLE_ID)
            target_type = target_item.data(0, ROLE_TYPE)

            if drop_indicator == QAbstractItemView.OnItem and target_type == "folder":
                parent_id = target_id
            elif drop_indicator == QAbstractItemView.AboveItem:
                p = target_item.parent()
                parent_id = p.data(0, ROLE_ID) if p else None
                before_id = target_id
            elif drop_indicator == QAbstractItemView.BelowItem:
                p = target_item.parent()
                parent_id = p.data(0, ROLE_ID) if p else None
                # before = next sibling
                idx = (target_item.parent() or self.invisibleRootItem()).indexOfChild(target_item)
                next_item = (target_item.parent() or self.invisibleRootItem()).child(idx + 1)
                before_id = next_item.data(0, ROLE_ID) if next_item else None

        self.item_dropped.emit(dragged_id or "", parent_id or "", before_id or "")
        event.accept()

    def dragEnterEvent(self, event):
        md = event.mimeData()
        if md.hasUrls() and event.source() is not self:
            event.setDropAction(Qt.CopyAction)   # 外部(ブラウザ/OS)からのファイル
            event.accept()                       # （移動の表示も出さない）
        else:
            super().dragEnterEvent(event)        # 内部の並び替え

    def dragMoveEvent(self, event):
        md = event.mimeData()
        if md.hasUrls() and event.source() is not self:
            event.setDropAction(Qt.CopyAction)   # 外部ファイルのドロップ
            event.accept()
        else:
            # 内部並び替え: 標準処理に委譲してドロップ位置インジケータを更新する
            # （怠ると dropIndicatorPosition が不正確になり並び替えが効かない）
            super().dragMoveEvent(event)


# ---------------------------------------------------------------------------
# Bookmark Panel
# ---------------------------------------------------------------------------

class BookmarkPanel(QWidget):
    """
    Signals
    -------
    navigate_requested(path)   : browser should navigate to this path
    open_requested(path)       : open file in Maya
    import_requested(path)     : import file in Maya
    reference_requested(path)  : reference file in Maya
    """

    navigate_requested  = Signal(str)
    open_requested      = Signal(str)
    import_requested    = Signal(str)
    reference_requested = Signal(str)

    # r133: フォルダの開閉を覚える。«閉じているフォルダの id» を持つ。
    # 開いている側を持つと、新しく作ったフォルダがたたむ状態で現れる。
    # 従来の振る舞い（expandAll）を既定にしたいので閉じたものだけ記録する。
    EXPAND_KEY = "bookmark_collapsed_ids"

    def __init__(self, bookmark_manager: BookmarkManager, parent=None,
                 settings_manager=None):
        super().__init__(parent)
        self._bm = bookmark_manager
        self._sm = settings_manager
        self._bm.register_on_change(self._on_bookmarks_changed)
        # 表示用の状態（永続データには手を加えない）
        self._sort_on = False        # ソート表示のOn/Off（元の並びは保持）
        self._sort_desc = False      # 降順フラグ
        self._filter_text = ""       # フィルタ文字列
        self._collapsed = set()      # r133: 閉じているフォルダの id
        self._load_expand_state()
        self._build_ui()
        self._populate()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        # 視認性の階層（r56）: サイドバーは «脇役» の面（theme_engine の #mfmSidePanel）
        self.setObjectName("mfmSidePanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header bar
        header = QWidget()
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(dpx(4), dpx(4), dpx(4), dpx(4))
        h_layout.setSpacing(dpx(4))
        h_layout.addWidget(QLabel(tr("ブックマーク", "Bookmarks")))
        h_layout.addStretch()

        add_folder_btn = QToolButton()
        face(add_folder_btn, "📁+")
        add_folder_btn.setToolTip(tr("フォルダを追加", "Add folder"))
        add_folder_btn.clicked.connect(self._add_folder)
        h_layout.addWidget(add_folder_btn)

        layout.addWidget(header)

        # ── Filter / Sort バー ───────────────────────────────────────
        tools = QWidget()
        t_layout = QHBoxLayout(tools)
        t_layout.setContentsMargins(dpx(4), 0, dpx(4), dpx(4))
        t_layout.setSpacing(dpx(4))

        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText(tr("フィルター...", "Filter..."))
        self._filter_edit.setClearButtonEnabled(True)
        self._filter_edit.textChanged.connect(self._on_filter_changed)
        self._filter_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._filter_edit.setMinimumWidth(dpx(48))
        t_layout.addWidget(self._filter_edit, 1)

        # ソート On/Off（元の並びは保持。Offで元順に戻る）
        self._sort_btn = QToolButton()
        face(self._sort_btn, tr("↕ ソート", "↕ Sort"))
        self._sort_btn.setToolTip(tr("名前順で表示（元の並びは保持。OFFで元の順序に戻る）",
                                     "Sort by name (original order kept; OFF restores it)"))
        self._sort_btn.setCheckable(True)
        self._sort_btn.toggled.connect(self._on_sort_toggled)
        t_layout.addWidget(self._sort_btn)

        # 昇順/降順トグル（ソートON時のみ有効）
        self._sort_dir_btn = QToolButton()
        self._sort_dir_btn.setText("A→Z")
        self._sort_dir_btn.setToolTip(tr("昇順 / 降順を切替", "Toggle ascending / descending"))
        self._sort_dir_btn.setEnabled(False)
        self._sort_dir_btn.clicked.connect(self._on_sort_dir_toggled)
        t_layout.addWidget(self._sort_dir_btn)

        # ソート順を本来の並びとして確定（確定後ソートはOFF）
        self._apply_sort_btn = QToolButton()
        face(self._apply_sort_btn, tr("✓ 確定", "✓ Apply"))
        self._apply_sort_btn.setToolTip(tr(
            "現在のソート順を本来の並び順として保存します（適用後ソートはOFF）",
            "Save the current sort order as the stored order (sort turns OFF after applying)"))
        self._apply_sort_btn.setEnabled(False)
        self._apply_sort_btn.clicked.connect(self._apply_sort_to_order)
        t_layout.addWidget(self._apply_sort_btn)
        self._tools = tools

        layout.addWidget(tools)

        # Tree
        self._tree = BookmarkTree()
        self._tree.item_dropped.connect(self._on_item_dropped)
        self._tree.external_paths_dropped.connect(self._on_external_paths)
        self._tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._show_context_menu)
        self._tree.setAcceptDrops(True)
        # r133: フォルダの開閉を覚える
        self._tree.itemExpanded.connect(self._on_item_expand_changed)
        self._tree.itemCollapsed.connect(self._on_item_expand_changed)
        layout.addWidget(self._tree)

        # Drag-drop from external (file paths)
        self.setAcceptDrops(True)

        # 並べ替えD&Dの有効/無効を現在の状態に合わせて初期化
        self._update_drag_state()

    # ------------------------------------------------------------------
    # Populate
    # ------------------------------------------------------------------

    def _populate(self):
        self._tree.blockSignals(True)
        self._tree.clear()
        for node in self._ordered_filtered_tree():
            item = self._build_item(node)
            self._tree.addTopLevelItem(item)
        if self._filter_text:
            # 絞り込み中は全開く（閉じたフォルダの中の一致が見えないと困る）。
            # この時の開閉は «意思» では無いので記録しない。
            self._tree.expandAll()
        else:
            self._apply_expand_state()
        self._tree.blockSignals(False)

    # ------------------------------------------------------------------
    # フォルダの開閉を覚える（r133）
    # ------------------------------------------------------------------

    def _load_expand_state(self):
        if self._sm is None:
            return
        try:
            ids = self._sm.get(self.EXPAND_KEY, [])
            if isinstance(ids, list):
                self._collapsed = set(str(x) for x in ids if x)
        except Exception as _e:
            _swallow(_e, "ui/bookmark_panel.py _load_expand_state")

    def _apply_expand_state(self):
        """閉じていたと記録されているフォルダだけたたむ。残りは開く。"""
        def walk(item):
            if item.childCount():
                bid = item.data(0, ROLE_ID)
                item.setExpanded(str(bid) not in self._collapsed)
            for i in range(item.childCount()):
                walk(item.child(i))
        for i in range(self._tree.topLevelItemCount()):
            walk(self._tree.topLevelItem(i))

    def _on_item_expand_changed(self, item):
        if self._filter_text:
            return                  # 絞り込み中の開閉は覚えない
        bid = item.data(0, ROLE_ID)
        if not bid:
            return
        bid = str(bid)
        if item.isExpanded():
            self._collapsed.discard(bid)
        else:
            self._collapsed.add(bid)
        self._save_expand_state()

    def _save_expand_state(self):
        if self._sm is None:
            return
        try:
            self._sm.set(self.EXPAND_KEY, sorted(self._collapsed))
        except Exception as _e:
            _swallow(_e, "ui/bookmark_panel.py _save_expand_state")

    # ------------------------------------------------------------------
    # Sort / Filter （表示のみ。永続データは変更しない）
    # ------------------------------------------------------------------

    def _ordered_filtered_tree(self) -> List[BookmarkNode]:
        """ソート(表示用)・フィルタを適用したツリーのコピーを返す。"""
        tree = self._bm.get_tree()
        if self._sort_on:
            tree = self._sort_nodes(tree)
        if self._filter_text:
            tree = self._filter_nodes(tree, self._filter_text.lower())
        return tree

    def _sort_nodes(self, nodes: List[BookmarkNode]) -> List[BookmarkNode]:
        """各階層を名前順に並べ替える（再帰）。"""
        ordered = sorted(
            nodes,
            key=lambda n: n.get("name", "").lower(),
            reverse=self._sort_desc,
        )
        for n in ordered:
            if n.get("type") == "folder":
                n["children"] = self._sort_nodes(n.get("children", []))
        return ordered

    def _filter_nodes(self, nodes: List[BookmarkNode], text: str) -> List[BookmarkNode]:
        """名前/パスに text を含むノードのみ残す。一致する子を持つフォルダも残す。"""
        out: List[BookmarkNode] = []
        for n in nodes:
            if n.get("type") == "folder":
                kids = self._filter_nodes(n.get("children", []), text)
                if kids or self._match(n, text):
                    nn = dict(n)
                    nn["children"] = kids
                    out.append(nn)
            elif self._match(n, text):
                out.append(n)
        return out

    @staticmethod
    def _match(node: BookmarkNode, text: str) -> bool:
        return (text in node.get("name", "").lower()
                or text in node.get("path", "").lower())

    def _on_filter_changed(self, text: str):
        self._filter_text = text.strip()
        self._update_drag_state()
        self._populate()

    def _on_sort_toggled(self, checked: bool):
        self._sort_on = checked
        self._sort_dir_btn.setEnabled(checked)
        self._apply_sort_btn.setEnabled(checked)
        self._update_drag_state()
        self._populate()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_tools()

    def _fit_tools(self):
        """幅が足りない時は、並べ替えと確定を絵だけにする（«…» だけになって読めなかった。2026-12-26）。"""
        btns = (self._sort_btn, self._apply_sort_btn)
        for b in btns:
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        need = sum(b.sizeHint().width() for b in btns + (self._sort_dir_btn,)) + dpx(48 + 20)    # 検索欄と余白
        if need > self.width():
            for b in btns:
                b.setToolButtonStyle(Qt.ToolButtonIconOnly)

    def _on_sort_dir_toggled(self):
        self._sort_desc = not self._sort_desc
        self._sort_dir_btn.setText("Z→A" if self._sort_desc else "A→Z")
        if self._sort_on:
            self._populate()

    def _update_drag_state(self):
        """ソートON・フィルタ中は内部の並べ替えD&Dを無効化（表示≠保存順のため）。"""
        reorder_ok = not self._sort_on and not self._filter_text
        self._tree.setDragEnabled(reorder_ok)
        self._tree.setDragDropMode(
            QAbstractItemView.InternalMove if reorder_ok
            else QAbstractItemView.DropOnly
        )

    def _apply_sort_to_order(self):
        """現在のソート順を本来の並び順として永続化し、ソートをOFFにする。"""
        if not self._sort_on:
            return
        sorted_tree = self._sort_nodes(self._bm.get_tree())
        self._persist_order(None, sorted_tree)  # 末尾でまとめて save
        # ソートOFFへ（確定後の本来順 = ソート順 になる）
        self._sort_on = False
        self._sort_btn.setChecked(False)   # toggled→_on_sort_toggled が populate も実行
        self.status_message_safe(tr("ブックマークの並び順を確定しました", "Bookmark order fixed"))

    def _persist_order(self, parent_id: Optional[str], nodes: List[BookmarkNode]):
        """ソート済みツリーの順序を reorder_in_place で各階層へ反映（再帰）。"""
        ordered_ids = [n["id"] for n in nodes]
        # 個々の reorder では保存せず、ルート呼び出しの最後に一括保存する
        self._bm.reorder_in_place(parent_id, ordered_ids, save=False)
        for n in nodes:
            if n.get("type") == "folder":
                self._persist_order(n["id"], n.get("children", []))
        if parent_id is None:
            self._bm.save()  # ここで永続化＋変更通知（→ _populate 再実行）

    def status_message_safe(self, msg: str):
        """ステータス通知（このパネルにstatusシグナルが無くても安全に握りつぶす）。"""
        sig = getattr(self, "status_message", None)
        if sig is not None:
            try:
                sig.emit(msg)
                return
            except Exception as _e:
                _swallow(_e, "ui/bookmark_panel.py:380 status_message_safe")
        print(f"[BookmarkPanel] {msg}")

    def _build_item(self, node: BookmarkNode) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        item.setData(0, ROLE_ID,   node["id"])
        item.setData(0, ROLE_TYPE, node.get("type", "generic"))
        item.setData(0, ROLE_PATH, node.get("path", ""))

        label = node.get("name", "")
        icon  = _icon_for(node)
        item.setText(0, f"{icon}  {label}")

        color = node.get("color")
        if color:
            item.setForeground(0, QColor(color))

        # Tooltip = full path
        path = node.get("path", "")
        if path:
            item.setToolTip(0, path)

        # Children
        for child in node.get("children", []):
            item.addChild(self._build_item(child))

        return item

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _on_bookmarks_changed(self, tree):
        self._populate()

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int):
        btype = item.data(0, ROLE_TYPE)
        path  = item.data(0, ROLE_PATH)
        if btype == "folder" or not path:
            return
        self.navigate_requested.emit(path)

    def _on_item_dropped(self, moved_id: str, parent_id: str, before_id: str):
        self._bm.move(
            moved_id,
            parent_id or None,
            before_id or None,
        )

    # ------------------------------------------------------------------
    # Context menu
    # ------------------------------------------------------------------

    def set_dcc_target_provider(self, fn):
        """«ヘッダで選択中の DCC» を返す関数を注入する（r125）。"""
        self._dcc_target_provider = fn

    def _dcc_icon_for(self, path: str):
        """その項目を送る先の DCC のアイコン。拡張子で決まる分はそれを優先する。"""
        from ui.dcc_header import dcc_app_icon
        target = "maya"
        try:
            fn = self._dcc_target_provider
            if callable(fn):
                v = fn()
                target = "blender" if v == "blender" else "maya"
        except Exception:
            target = "maya"
        try:
            from core.file_operations import dcc_for_path
            target = dcc_for_path(path, target)
        except Exception:
            pass
        return dcc_app_icon(target)

    def _show_context_menu(self, pos: QPoint):
        item = self._tree.itemAt(pos)
        menu = QMenu(self)

        if item:
            btype = item.data(0, ROLE_TYPE)
            path  = item.data(0, ROLE_PATH)
            bid   = item.data(0, ROLE_ID)

            if path:
                nav_act = menu.addAction(glyph_icon("🗂"), tr("ここへ移動", "Go here"))
                nav_act.triggered.connect(lambda: self.navigate_requested.emit(path))

            if btype in ("file",) and path:
                menu.addSeparator()
                # r142: 送り先の DCC はアイコンで示す（ブラウザの右クリックと合わせる）
                _ic = self._dcc_icon_for(path)
                open_act = menu.addAction(_ic, tr("開く", "Open"))
                open_act.triggered.connect(lambda: self.open_requested.emit(path))
                imp_act = menu.addAction(_ic, tr("インポート", "Import"))
                imp_act.triggered.connect(lambda: self.import_requested.emit(path))
                ref_act = menu.addAction(_ic, tr("リファレンス", "Reference"))
                ref_act.triggered.connect(lambda: self.reference_requested.emit(path))

            menu.addSeparator()

            ren_act = menu.addAction(glyph_icon("✏"), tr("名前変更...", "Rename..."))
            ren_act.triggered.connect(lambda: self._rename_item(item, bid))

            color_menu = menu.addMenu(tr("色を設定", "Set color"))
            for name, hex_color in [
                (tr("赤", "Red"), "#E87070"), (tr("オレンジ", "Orange"), "#E8A070"),
                (tr("黄", "Yellow"), "#E8E070"), (tr("緑", "Green"), "#70E870"),
                (tr("青", "Blue"), "#70A0E8"), (tr("なし", "None"), None)
            ]:
                act = color_menu.addAction(name)
                act.triggered.connect(lambda checked=False, c=hex_color: self._bm.set_color(bid, c))

            menu.addSeparator()
            del_act = menu.addAction(glyph_icon("🗑"), tr("削除", "Delete"))
            del_act.triggered.connect(lambda: self._remove_item(bid))

        menu.addSeparator()
        add_folder_act = menu.addAction(glyph_icon("📁"), tr("新しいフォルダ...", "New folder..."))
        add_folder_act.triggered.connect(self._add_folder)

        menu.exec_(self._tree.viewport().mapToGlobal(pos))
        menu.deleteLater()      # r124: 右クリックの回数だけ溜めない

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _add_folder(self):
        name, ok = QInputDialog.getText(self, tr("新しいフォルダ", "New Folder"), tr("フォルダ名:", "Folder name:"))
        if ok and name:
            # Add under selected folder if possible
            selected = self._tree.currentItem()
            parent_id = None
            if selected and selected.data(0, ROLE_TYPE) == "folder":
                parent_id = selected.data(0, ROLE_ID)
            self._bm.add_folder(name, parent_folder_id=parent_id)

    def _rename_item(self, item: QTreeWidgetItem, bid: str):
        old_name = item.text(0).split("  ", 1)[-1]
        new_name, ok = QInputDialog.getText(self, tr("名前変更", "Rename"), tr("新しい名前:", "New name:"), text=old_name)
        if ok and new_name:
            self._bm.rename(bid, new_name)

    def _remove_item(self, bid: str):
        ret = QMessageBox.question(self, tr("削除確認", "Confirm Delete"),
                                   tr("このブックマークを削除しますか？",
                                      "Delete this bookmark?"),
                                   QMessageBox.Yes | QMessageBox.No)
        if ret == QMessageBox.Yes:
            self._bm.remove(bid)

    # ------------------------------------------------------------------
    # Public: add bookmark from browser panel
    # ------------------------------------------------------------------

    def add_path(self, path: str, btype: str = "directory"):
        """Called by BrowserPanel context menu 'Add bookmark'."""
        from core import fast_stat as _fs
        if not path or self._bm.is_bookmarked(path):
            return
        if btype == "directory" or _fs.real_dir(path):
            self._bm.add_directory(path)
        else:
            self._bm.add_file(path)

    def _on_external_paths(self, paths):
        """ブラウザ等からD&Dされたパス群をブックマークに追加。"""
        from core import fast_stat as _fs
        for p in paths:
            if not p or self._bm.is_bookmarked(p):
                continue
            if _fs.real_dir(p, unknown=False):
                self._bm.add_directory(p)
            elif _fs.isfile(p):
                self._bm.add_file(p)

    # ------------------------------------------------------------------
    # Accept drops from browser / OS
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        # r124: ツリー側（BookmarkTree.dropEvent → external_paths_dropped）と
        # «同じ経路» に揃える。以前はここだけ重複チェックが無く、同じフォルダを
        # 2 回ドロップすると同じブックマークが 2 つ並んだ。
        urls = event.mimeData().urls()
        if urls:
            paths = [u.toLocalFile() for u in urls if u.toLocalFile()]
            if paths:
                self._on_external_paths(paths)
                from ui.browser_util import accept_drop_as_copy
                accept_drop_as_copy(event)      # r146: 元を消させない
                return
        event.ignore()
