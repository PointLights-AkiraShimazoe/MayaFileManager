"""
Flat Column
===========
複数フォルダ選択（または単一フォルダ＋平坦化トグル）時に、通常のカラムビューの
«次のカラム» としてインライン表示する「平坦カラム」。別ビューには切り替えない。

- 選択フォルダ群以下の全ファイルを階層無視で平坦に一覧（core.merge_browse.flatten_files）
- そのカラム専用のフィルタ／ソート（名前・種類・日付・サイズ／昇順降順）が使える
- set_sources() で選択が変わるたびに動的更新

QFileSystemModel ベースの通常カラムとは独立に、QStandardItemModel + 軽量プロキシで動く。
"""
from core.diag import swallow as _swallow  # r112

import os

from core.compat import (
    Qt, Signal, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit,
    QToolButton, QListView, QAbstractItemView, QSortFilterProxyModel,
    QFileInfo, QApplication, QDrag, QMimeData, QTimer, QUrl, QSize,
)

try:  # PySide6
    from PySide6.QtGui import QStandardItemModel, QStandardItem
    try:
        from PySide6.QtGui import QFileIconProvider
    except ImportError:
        from PySide6.QtWidgets import QFileIconProvider
except ImportError:  # PySide2
    from PySide2.QtGui import QStandardItemModel, QStandardItem
    from PySide2.QtWidgets import QFileIconProvider

from core.compat import QtCore
from core.merge_browse import flatten_files
from core.side_lane import Lane
from core.file_operations import open_with_default_app
from core.i18n import tr
from core.line_icons import face
from core.own_theme import qss_vars
from core.ui_scale import dcss, dpx, fit_minimum
from ui.elide_combo import ElideCombo

_PATH_ROLE = Qt.UserRole + 1
_SIZE_ROLE = Qt.UserRole + 2
_MTIME_ROLE = Qt.UserRole + 3
GATHER_WAIT_SEC = 1.0        # 一覧を集めるのを画面が待つ上限。間に合わない分は、届いた時に並べる


def _gather(dirs, recursive):
    """[(パス, 大きさ, 更新日時)]。ディスクを読むので、画面のスレッドでは呼ばない。"""
    out = []
    for fp in flatten_files(dirs, recursive=recursive):
        try:
            st = os.stat(fp)
            out.append((fp, st.st_size, st.st_mtime))
        except OSError:
            out.append((fp, None, None))
    return out


class _DragListView(QListView):
    """平坦ビューの一覧（r74）: 複数選択したまま D&D できる QListView。

    QStandardItemModel の既定 mimeData はファイル URL を持たないため、
    自前で text/uri-list を作って QDrag する。Explorer 同様、«選択済み項目»
    を修飾キーなしで押した時は選択を崩さず（プレスを保留）、
    - Move 閾値を超えたら選択全体をドラッグ
    - 動かさずに離したらその項目だけの単一選択に確定（clicked も発火）
    未選択項目・修飾キー付きの «押下» は QListView 標準の選択処理に任せるが、
    その後の移動は自前でドラッグにする（下記）。
    ドラッグ終了は drag_finished(paths) で通知（落下先が DCC なら親が処理）。

    r146: **左ボタンが押されている間の MouseMove は Qt に渡さない。**
    QAbstractItemView::mouseMoveEvent は左ボタン押下中に動いただけで
    DragSelectingState に入り、«Clear|SelectCurrent» で前回の押下位置から
    カーソルまでの矩形を選び直す。閾値未満（1〜9px）の最初の数イベントを
    素通ししていたため、
    - 複数選択を掴んだ瞬間に «前回クリックした項目〜掴んだ項目» の範囲だけが
      残り、それ以外が選択から落ちる（「D&D を始めたら一つ欠ける」）
    - 未選択の 1 点を掴んでそのまま動かすと、ドラッグにならず範囲選択が
      走る（「1 点だけを D&D したいのに全てが選択される」）
    になっていた（ユーザー報告 2026-10-15）。カラム側は r94 で同じ理由で
    «必ず消費» にしてある。未選択の 1 点は押下で単一選択にしてから、
    その 1 点を掴んだ扱いにする（Explorer と同じ）。"""

    drag_finished = Signal(list)

    # r144: ホイール 1 ノッチで送る行数（ユーザー指摘 2026-10-08
    # 「平坦ビューで多くのファイルが縦に並んだ際、リスト表示と違って
    #   スクロール速度が遅すぎる」）。
    # 平坦ビューは «フォルダを跨いで» 全部並ぶため、カラムと同じ 3 行/ノッチだと
    # 件数に比例してホイールが終わらない。端まで WHEEL_TARGET_NOTCHES 回程度で
    # 行けるように 1 ノッチの行数を増やし、行き過ぎは上限で止める。
    from ui.wheel_speed import WHEEL_TARGET_NOTCHES, WHEEL_MAX_ROWS   # 互換（r144）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending = None          # (pos, index, release_action)
        # release_action: "single"  … 動かさず離したら単一選択に確定（clicked）
        #                 "deselect"… 動かさず離したら Ctrl トグル解除
        #                 "qt"      … 押下は Qt に渡した。離す時も Qt に渡す
        self._path_role = _PATH_ROLE

    def wheel_rows(self) -> int:
        """このホイールノッチで送る行数。件数が少ない時は OS 設定のまま。
        r146: 物差しは ui/wheel_speed（サムネイル表示も同じ）。"""
        from ui.wheel_speed import rows_per_notch
        return rows_per_notch(self)

    def wheelEvent(self, e):
        # r146（ユーザー指摘 2026-10-23「サムネ表示の時の縦スクロールの遅さが
        # 解消していません」）: リスト表示だけだったのをサムネイル表示にも。
        # 修飾キー付き（Ctrl＝サイズ変更など）は標準の挙動に任せる。
        try:
            from ui.wheel_speed import handle_wheel
            if handle_wheel(self, e):
                return
        except Exception as _e:
            _swallow(_e, "ui/flat_column.py _DragListView.wheelEvent")
        return super().wheelEvent(e)

    def _selected_paths(self):
        out = []
        seen = set()
        for idx in self.selectedIndexes():
            if idx.column() != 0:
                continue
            p = self.model().data(idx, self._path_role)
            if p and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def _event_pos(self, event):
        try:
            return event.position().toPoint()
        except AttributeError:
            return event.pos()

    def mousePressEvent(self, event):
        pos = self._event_pos(event)
        idx = self.indexAt(pos)
        sm = self.selectionModel()
        mods = event.modifiers()
        # r125: Ctrl（Shift 無し）も «ドラッグ候補» にする。
        # 従来は修飾キー無しの時だけ候補にしており、Ctrl を押したまま
        # 掴むと Qt 標準の処理に落ちて «その場でトグル»＝掴んだ項目が
        # 選択から外れていた（ユーザー報告 2026-10-06
        # 「複数選択をし、D&D をすると一つ選択が外れる」）。
        # Explorer と同じく «離した時に初めてトグル» にする。
        ctrl_only = bool(mods & Qt.ControlModifier) and not (mods & Qt.ShiftModifier)
        left = event.button() == Qt.LeftButton
        if (left and idx.isValid() and sm is not None
                and sm.isSelected(idx) and (mods == Qt.NoModifier or ctrl_only)):
            self._pending = (pos, idx, "deselect" if ctrl_only else "single")
            self.setFocus(Qt.MouseFocusReason)
            return                      # 選択を崩さない（ドラッグ候補）
        self._pending = None
        super().mousePressEvent(event)
        # r146: 未選択の項目（修飾キー付きも含む）は Qt が押下で選択を
        # 組み替えた。ここからの移動は «その選択» を掴んだドラッグにする。
        # 空白の押下（idx 無効）は Qt の矩形選択に任せる。
        if left and idx.isValid():
            self._pending = (pos, idx, "qt")

    def mouseMoveEvent(self, event):
        if self._pending is not None and (event.buttons() & Qt.LeftButton):
            pos = self._event_pos(event)
            if (pos - self._pending[0]).manhattanLength() >= QApplication.startDragDistance():
                self._pending = None
                self._start_drag()
            # r146: 閾値未満でも Qt に渡さない（渡すと矩形選択で選択が崩れる。
            # クラス docstring 参照）。
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pending is not None:
            _pos, idx, action = self._pending
            self._pending = None
            if action == "qt":
                super().mouseReleaseEvent(event)
                return
            sm = self.selectionModel()
            if sm is not None and idx.isValid():
                from core.compat import QtCore as _QC
                QISM = _QC.QItemSelectionModel
                if action == "deselect":
                    # r125: ドラッグに至らなかった Ctrl+クリック＝トグル解除
                    sm.select(idx, QISM.Deselect | QISM.Rows)
                else:
                    sm.select(idx, QISM.ClearAndSelect | QISM.Rows)
                    sm.setCurrentIndex(idx, QISM.NoUpdate)
                    self.clicked.emit(idx)
            return
        super().mouseReleaseEvent(event)

    def _start_drag(self):
        paths = self._selected_paths()
        if not paths:
            return
        # r90: 親（BrowserPanel）が DCC 対応の mime を用意していればそれを使う
        factory = getattr(self, "_mime_factory", None)
        if callable(factory):
            mime = factory(paths)
        else:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        self.last_mime = mime
        drag = QDrag(self)
        drag.setMimeData(mime)
        from ui.browser_util import mfm_drag_begin, mfm_drag_end
        mfm_drag_begin()       # コンパクトの見張りに «自分のドラッグ中» を伝える
        try:
            try:
                drag.exec(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
            except AttributeError:
                drag.exec_(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
        finally:
            mfm_drag_end()
        self.drag_finished.emit(list(paths))


def _sort_keys():
    return [("name", tr("名前", "Name")), ("type", tr("種類", "Type")),
            ("date", tr("日付", "Date")), ("size", tr("サイズ", "Size"))]


class _FlatProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._filter = ""
        self._exclude = ""
        self._key = "name"
        self._asc = True
        self.setDynamicSortFilter(True)

    def set_filter(self, text):
        self._filter = (text or "").lower()
        self.invalidateFilter()

    def set_exclude(self, text):
        self._exclude = (text or "").lower()
        self.invalidateFilter()

    def set_sort(self, key, asc):
        self._key = key
        self._asc = asc
        self.sort(-1)
        self.sort(0, Qt.AscendingOrder)

    def filterAcceptsRow(self, row, parent):
        if not self._filter and not self._exclude:
            return True
        idx = self.sourceModel().index(row, 0, parent)
        name = (self.sourceModel().data(idx) or "").lower()
        # 部分一致(substring)。"c00" は "c010" にヒットしない。
        if self._filter and self._filter not in name:
            return False
        if self._exclude and self._exclude in name:
            return False
        return True

    def lessThan(self, l, r):
        try:
            sm = self.sourceModel()
            an = (sm.data(l) or "").lower()
            bn = (sm.data(r) or "").lower()
            if self._key == "size":
                a, b = sm.data(l, _SIZE_ROLE) or 0, sm.data(r, _SIZE_ROLE) or 0
            elif self._key == "date":
                a, b = sm.data(l, _MTIME_ROLE) or 0, sm.data(r, _MTIME_ROLE) or 0
            elif self._key == "type":
                a = an.rsplit(".", 1)[-1] if "." in an else ""
                b = bn.rsplit(".", 1)[-1] if "." in bn else ""
                if a == b:
                    a, b = an, bn
            else:
                a, b = an, bn
            return (a < b) if self._asc else (a > b)
        except Exception:
            return False

    @staticmethod
    def _fuzzy(p, n):
        if p in n:
            return True
        it = iter(n)
        return all(c in it for c in p)


class FlatColumn(QWidget):
    """インライン平坦カラム（ヘッダ＝フィルタ＋ソート、本体＝平坦ファイル一覧）。"""

    file_activated = Signal(str)
    file_selected = Signal(str)
    closed = Signal()
    drag_finished = Signal(list)      # r74: D&D 終了（選択パス群）
    view_mode_changed = Signal(str)   # r120: "list" / "thumb"（保存は親の責務）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons = QFileIconProvider()
        self._sources = []
        self._lane = Lane("mfm-flat")
        self._late_box = None                # まだ届いていない一覧
        self._late_timer = QTimer(self)
        self._late_timer.setInterval(200)
        self._late_timer.timeout.connect(self._take_late)
        # r120: 表示モード（ユーザー指示「平坦表示でもサムネイルモードを
        # 選べるように」）。カラムと違い平坦カラムは «フォルダ» を持たないので、
        # 記憶はフォルダ別ではなく 1 つ（保存は親＝BrowserPanel が行う）。
        self._view_mode = "list"
        self._thumb_mgr = None
        self._thumb_prefetch_cb = None
        self._item_size = {"list": 16, "thumb": 96}
        fit_minimum(self, 200)
        self.setObjectName("mfmFlatCol")
        self.setStyleSheet(
            dcss("#mfmFlatCol{background:%(plane_flat)s;}"
            "QWidget#flatHdr{background:%(plane_flat_header)s;"
            "border-bottom:1px solid %(hairline)s;}"
            "QToolButton{background:%(fill_subtle)s;border:1px solid %(hairline)s;padding:0;}"
            "QToolButton:hover{background:%(fill_subtle_hover)s;}"
            "QToolButton:checked{background:%(primary)s;border-color:%(primary_edge)s;}"
            "QToolButton#mfmOrder:checked{background:%(fill_subtle)s;border-color:%(hairline)s;}"
            "QListView{background:%(plane_flat)s;color:%(on_surface)s;border:none;}"
            % qss_vars())
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        hdr = QWidget(self)
        hdr.setObjectName("flatHdr")
        hl = QVBoxLayout(hdr)
        hl.setContentsMargins(dpx(3), dpx(3), dpx(3), dpx(3))
        hl.setSpacing(dpx(3))
        frow = QHBoxLayout()
        frow.setContentsMargins(0, 0, 0, 0)
        frow.setSpacing(dpx(3))
        self._title = QLineEdit(hdr)
        self._title.setPlaceholderText(tr("フィルタ（平坦）", "Filter (flat)"))
        self._title.setClearButtonEnabled(True)
        self._title.setFixedHeight(dpx(25))
        self._title.textChanged.connect(lambda t: self._proxy.set_filter(t))
        self._excl = QLineEdit(hdr)
        self._excl.setPlaceholderText(tr("排他", "Exclude"))
        self._excl.setClearButtonEnabled(True)
        self._excl.setFixedHeight(dpx(25))
        self._excl.setToolTip(tr("入力に一致するファイルを除外",
                                 "Hide files matching this text"))
        self._excl.textChanged.connect(lambda t: self._proxy.set_exclude(t))
        frow.addWidget(self._title, 1)
        frow.addWidget(self._excl, 1)
        hl.addLayout(frow)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(dpx(3))
        self._sort_combo = ElideCombo(hdr)
        self._sort_combo.setFixedHeight(dpx(25))
        for key, label in _sort_keys():
            self._sort_combo.addItem(label, key)
        self._order_btn = QToolButton(hdr)
        self._order_btn.setObjectName("mfmOrder")
        self._order_btn.setCheckable(True)
        self._order_btn.setFixedSize(dpx(26), dpx(25))
        face(self._order_btn, "▲")
        self._order_btn.setToolTip(tr("昇順／降順", "Ascending / Descending"))
        self._sort_combo.currentIndexChanged.connect(lambda _i: self._apply_sort())
        self._order_btn.clicked.connect(lambda _c=False: self._apply_sort())
        self._view_btn = QToolButton(hdr)
        face(self._view_btn, "▦")
        self._view_btn.setCheckable(True)
        self._view_btn.setFixedSize(dpx(26), dpx(25))
        self._view_btn.setToolTip(tr("リスト⇄サムネイル切替",
                                     "Toggle list/thumbnail view"))
        self._view_btn.clicked.connect(
            lambda _c=False: self.set_view_mode(
                "thumb" if self._view_mode == "list" else "list", remember=True))
        self._close_btn = QToolButton(hdr)
        face(self._close_btn, "✕")
        self._close_btn.setFixedSize(dpx(26), dpx(25))
        self._close_btn.setToolTip(tr("平坦カラムを閉じる", "Close flat column"))
        self._close_btn.clicked.connect(self.closed.emit)
        row.addWidget(self._sort_combo, 1)
        row.addWidget(self._order_btn, 0)
        row.addWidget(self._view_btn, 0)
        row.addWidget(self._close_btn, 0)
        hl.addLayout(row)
        lay.addWidget(hdr, 0)

        self._src = QStandardItemModel(self)
        self._proxy = _FlatProxy(self)
        self._proxy.setSourceModel(self._src)
        self._proxy.sort(0, Qt.AscendingOrder)
        self._view = _DragListView(self)
        self._view.setModel(self._proxy)
        self._view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._view.setUniformItemSizes(True)
        # r144: カラムと同じ «行送り» を明示（ホイール量の基準を揃える）
        self._view.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        self._view.setDragEnabled(False)     # ドラッグは _DragListView が自前で行う
        self._view.drag_finished.connect(self.drag_finished)
        self._view.clicked.connect(self._on_clicked)
        self._view.activated.connect(self._on_activated)
        lay.addWidget(self._view, 1)

    # ── r120: 表示モード（リスト／サムネイル）────────────────────────
    def set_thumb_mgr(self, mgr):
        """サムネイル供給元。設定後にサムネイル表示が選べるようになる。"""
        self._thumb_mgr = mgr
        if self._view_mode == "thumb":
            self._apply_view_mode()

    def set_thumb_prefetch_callback(self, cb):
        """サムネイル先読みの依頼先 cb(paths)。サムネイル表示に «してから» 呼ぶ
        （リスト表示で走らせても無駄なだけ。カラム側と同じ考え方）。"""
        self._thumb_prefetch_cb = cb

    def view_mode(self) -> str:
        return self._view_mode

    def set_view_mode(self, mode: str, remember: bool = False):
        """"list" / "thumb" を切り替える。
        remember=True のときだけ view_mode_changed を出す（保存は親の責務。
        復元で呼ばれた分まで保存すると «最近の状態» を上書きしてしまう）。"""
        mode = "thumb" if mode == "thumb" else "list"
        self._view_mode = mode
        try:
            self._view_btn.setChecked(mode == "thumb")
        except Exception as _e:
            _swallow(_e, "ui/flat_column.py set_view_mode(btn)")
        self._apply_view_mode()
        if remember:
            self.view_mode_changed.emit(mode)

    def item_size(self, mode: str = None) -> int:
        return int(self._item_size.get(mode or self._view_mode, 16))

    def set_item_size(self, px: int, mode: str = None):
        """表示サイズ(px)。モードごとに別の値を持つ（カラムと同じ）。"""
        mode = mode or self._view_mode
        self._item_size["thumb" if mode == "thumb" else "list"] = max(8, int(px))
        if (mode == "thumb") == (self._view_mode == "thumb"):
            self._apply_view_mode()

    def _is_dir_index(self, index) -> bool:
        """バッジ描画用（I/O なし）。平坦ビューはファイルだけ並ぶ。"""
        return False

    def _apply_view_mode(self):
        from ui.browser_delegates import ThumbnailDelegate
        px = dpx(self.item_size())     # 保存は 100% の時の値
        v = self._view
        try:
            v.setIconSize(QSize(px, px))
            if self._view_mode == "thumb" and self._thumb_mgr is not None:
                v.setViewMode(QListView.IconMode)
                v.setResizeMode(QListView.Adjust)
                v.setWrapping(True)
                v.setSpacing(dpx(6))
                v.setGridSize(QSize(px + dpx(18), px + ThumbnailDelegate._TEXT_H + dpx(8)))
                v.setItemDelegate(ThumbnailDelegate(
                    self._thumb_mgr, px, v, path_of_index=self._path_of))
                self._request_prefetch()
            else:
                v.setViewMode(QListView.ListMode)
                v.setWrapping(False)
                v.setSpacing(0)
                v.setGridSize(QSize())
                # r146（ユーザー報告 2026-10-13）:
                #   「平坦モードに P4V やクラウドストレージのアイコンが
                #     つかないのも同様にお願いします。」
                # ここが素の QStyledItemDelegate だったので、平坦ビューには
                # 連携バッジが **一度も出ていなかった**（カラム側は r58 から
                # StatusBadgeDelegate を使っている）。同じものを使う。
                from ui.browser_delegates import StatusBadgeDelegate
                v.setItemDelegate(StatusBadgeDelegate(
                    self._path_of, v, is_dir_of_index=self._is_dir_index))
            v.doItemsLayout()
            v.viewport().update()
        except Exception as _e:
            _swallow(_e, "ui/flat_column.py _apply_view_mode")

    def _request_prefetch(self):
        if self._view_mode != "thumb" or not callable(self._thumb_prefetch_cb):
            return
        try:
            self._thumb_prefetch_cb(self.all_paths())
        except Exception as _e:
            _swallow(_e, "ui/flat_column.py _request_prefetch")

    def refresh_thumbs(self):
        """サムネイルが届いた時の再描画（サムネイル表示の時だけ）。"""
        if self._view_mode == "thumb":
            try:
                self._view.viewport().update()
            except Exception as _e:
                _swallow(_e, "ui/flat_column.py refresh_thumbs")

    def _apply_sort(self):
        key = self._sort_combo.currentData()
        asc = not self._order_btn.isChecked()
        face(self._order_btn, "▲" if asc else "▼")
        self._proxy.set_sort(key, asc)

    def set_recursive(self, recursive: bool):
        """平坦化の深さ: True=全階層（既定）/ False=各フォルダ直下のみ。
        変更時は現在のソースで一覧を作り直す。"""
        recursive = bool(recursive)
        if getattr(self, "_recursive", True) == recursive:
            return
        self._recursive = recursive
        self.set_sources(self._sources)

    def is_recursive(self) -> bool:
        return bool(getattr(self, "_recursive", True))

    def set_sources(self, dirs):
        """選択フォルダ群を設定して平坦一覧を再構築する。"""
        self._sources = list(dirs or [])
        self._src.clear()
        srcs, deep, box = list(self._sources), getattr(self, "_recursive", True), []
        self._late_box = None
        done, _v = self._lane.run(lambda: box.append(_gather(srcs, deep)), GATHER_WAIT_SEC)
        if done:
            self._fill(box[0])
        else:                         # ドライブの返事が遅い。画面は待たず、届いた時に並べる
            self._late_box = box
            self._late_timer.start()

    def _take_late(self):
        box = self._late_box
        if box:
            self._late_box = None
            self._fill(box[0])
        if self._late_box is None:
            self._late_timer.stop()

    def _fill(self, rows):
        for fp, size, mtime in rows:
            it = QStandardItem(os.path.basename(fp))
            it.setEditable(False)
            # r146（ユーザー指示 2026-10-26）: マウスオーバーで «平坦化した
            # ルートからのパス» を出す。同じ名前のファイルがどのフォルダの
            # ものか見分けるため。
            it.setToolTip(self.tooltip_for(fp))
            try:
                it.setIcon(self._icons.icon(QFileInfo(fp)))
            except Exception as _e:
                _swallow(_e, "ui/flat_column.py:322 set_sources")
            it.setData(fp, _PATH_ROLE)
            if size is not None:
                it.setData(size, _SIZE_ROLE)
                it.setData(mtime, _MTIME_ROLE)
            self._src.appendRow(it)
        self._proxy.set_sort(self._sort_combo.currentData() or "name",
                             not self._order_btn.isChecked())
        self._request_prefetch()      # r120: 中身が変わったら先読みし直す

    def refresh(self):
        """同じフォルダ群で作り直し、選択を戻す。選んでいた物が消えていたら、同じ行の物を選ぶ。"""
        old = self.selected_paths()
        rows = [i.row() for i in self._view.selectedIndexes()]
        self.set_sources(list(self._sources))
        n, sm = self._proxy.rowCount(), self._view.selectionModel()
        if not old or not n or sm is None:
            return
        want = {os.path.normcase(p) for p in old}
        hit = [i for i in (self._proxy.index(r, 0) for r in range(n))
               if os.path.normcase(self._path_of(i) or "") in want]
        hit = hit or [self._proxy.index(min(min(rows), n - 1), 0)]
        for i in hit:
            sm.select(i, QtCore.QItemSelectionModel.Select)
        sm.setCurrentIndex(hit[0], QtCore.QItemSelectionModel.NoUpdate)
        self._view.scrollTo(hit[0])

    def root_relative_path(self, fp: str) -> str:
        """fp を «平坦化したルート» からの相対パスで返す（r146）。

        ルートが複数（複数選択で平坦化）の時は、どのルートかが分かるよう
        ルートのフォルダ名を先頭に付ける。どのルートにも入っていなければ
        フルパスのまま。"""
        try:
            nfp = os.path.normcase(os.path.normpath(fp))
            best = ""
            for r in self._sources or []:
                nr = os.path.normcase(os.path.normpath(r))
                if (nfp.startswith(nr.rstrip("\\/") + os.sep)
                        and len(nr) > len(best)):
                    best = r
            if not best:
                return os.path.normpath(fp)
            rel = os.path.relpath(os.path.normpath(fp), os.path.normpath(best))
            if len(self._sources) > 1:
                name = os.path.basename(os.path.normpath(best)) or os.path.normpath(best)
                rel = os.path.join(name, rel)
            return rel
        except Exception as _e:
            _swallow(_e, "ui/flat_column.py root_relative_path")
            return fp or ""

    def tooltip_for(self, fp: str) -> str:
        """平坦ビューの項目のツールチップ: 1 行目＝ルートからのパス、2 行目＝フルパス。"""
        rel = self.root_relative_path(fp)
        full = os.path.normpath(fp)
        return rel if rel == full else "%s\n%s" % (rel, full)

    def all_paths(self):
        """一覧にある全ファイルパス（連携状態の要求などに使う）。"""
        out = []
        for r in range(self._src.rowCount()):
            p = self._src.item(r).data(_PATH_ROLE)
            if p:
                out.append(p)
        return out

    def selected_paths(self):
        out = []
        for idx in self._view.selectedIndexes():
            p = self._proxy.data(idx, _PATH_ROLE)
            if p:
                out.append(p)
        return out

    def _path_of(self, index):
        return self._proxy.data(index, _PATH_ROLE) if index.isValid() else ""

    def _on_clicked(self, index):
        p = self._path_of(index)
        if p:
            self.file_selected.emit(p)

    def _on_activated(self, index):
        p = self._path_of(index)
        if p and os.path.isfile(p):
            try:
                open_with_default_app(p)
            except Exception as _e:
                _swallow(_e, "ui/flat_column.py:365 _on_activated")
