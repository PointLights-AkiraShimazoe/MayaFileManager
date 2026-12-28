"""
Quick Look — Space キーでその場でプレビュー（N-2 / r163）
==========================================================

選択中のファイルを、別のアプリを開かずに小さな窓で確かめる。
macOS Finder の Quick Look 相当。

- 開く／閉じる: Space（カラム・サムネイル・平坦・統合・書庫カラムのどこでも）。Esc でも閉じる
- 開いている間は選択に付いてくる（矢印キーで動かしても）
- 窓はフォーカスを奪わない（開いたまま矢印キーで選択を動かせる）
- 位置と大きさは覚える

対応:
- 画像（Qt が読める形式）: 縮小して表示（大きな画像も読み込み時に縮める）
- テキスト（.txt .md .json .py .mel .log .csv .xml .yaml .ini .usda .obj …）:
  先頭 64KB。UTF-8 で読めなければ Shift_JIS（cp932）
- .ma: Maya のバージョン＋先頭 / .mb: Maya のバージョン
- フォルダ: 中身の一覧（フォルダが先）
- 書庫の中のファイル: テンポラリへ展開した実体を表示（呼び出し側が渡す）
- その他: 種類・サイズ・更新日時
"""

import os
from datetime import datetime
from pathlib import Path

from core.i18n import tr
from core.own_theme import qss_vars
from core.ui_scale import dpx, fit_resize
from core.compat import (
    Qt, QSize, Signal,
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QStackedWidget,
    QPixmap, QFont, QImage,
)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp",
               ".tga", ".tif", ".tiff", ".ico", ".svg", ".psd"}
_TEXT_EXTS = {".txt", ".md", ".json", ".py", ".mel", ".log", ".csv", ".tsv",
              ".xml", ".yaml", ".yml", ".ini", ".cfg", ".usda", ".obj", ".mtl",
              ".bat", ".cmd", ".ps1", ".sh", ".html", ".htm", ".css", ".js",
              ".toml", ".lua", ".glsl", ".hlsl", ".fx", ".srt", ".ass", ".rtf"}
_TEXT_PREVIEW_BYTES = 65536
_IMAGE_MAX_SIDE = 2560          # これより大きい画像は読み込み時に縮める
_FOLDER_LIST_MAX = 300


def _human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:,.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def decode_text(data: bytes) -> str:
    """UTF-8（BOM 付きも）で読めなければ cp932。どちらも駄目なら置換して UTF-8。"""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError as e:
            # 先頭 64KB で切った時、最後の 1 文字が途中で切れているだけなら UTF-8 とみなす
            if enc == "utf-8" and e.start >= len(data) - 3:
                return data[:e.start].decode("utf-8")
    return data.decode("utf-8", errors="replace")


def load_scaled_image(path: str, max_side: int = _IMAGE_MAX_SIDE):
    """大きな画像は読み込み時に縮める（数十 MB の画像でも止まらないように）。"""
    try:
        from PySide6.QtGui import QImageReader
    except ImportError:
        from PySide2.QtGui import QImageReader
    r = QImageReader(path)
    r.setAutoTransform(True)
    sz = r.size()
    full = (sz.width(), sz.height()) if sz.isValid() else (0, 0)
    if sz.isValid() and max(sz.width(), sz.height()) > max_side:
        sz.scale(max_side, max_side, Qt.KeepAspectRatio)
        r.setScaledSize(sz)
    img = r.read()
    return img, full


def _icon_html(glyph):
    """情報カードの大きい絵（線のアイコンを画像として埋め込む）。"""
    from core.compat import QtCore
    from core.line_icons import GLYPHS, pixmap
    n = dpx(48)
    ba = QtCore.QByteArray()
    buf = QtCore.QBuffer(ba)
    buf.open(QtCore.QIODevice.WriteOnly)
    pixmap(GLYPHS.get(glyph, "file"), n, qss_vars()["on_surface_variant"], 2.0).save(buf, "PNG")
    return "<img width='%d' height='%d' src='data:image/png;base64,%s'>" % (
        n, n, bytes(ba.toBase64()).decode("ascii"))


class QuickLookWindow(QWidget):
    """モードレスのプレビュー窓。show_for(path) で内容を切り替える。"""

    visibility_changed = Signal(bool)

    def __init__(self, parent=None, sm=None):
        # Qt.Tool: タスクバーに出さない補助ウィンドウ
        super().__init__(parent, Qt.Tool | Qt.WindowStaysOnTopHint)
        self._sm = sm
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)   # 選択の操作を邪魔しない
        self.setObjectName("mfmQuickLook")
        self.setWindowTitle("Quick Look")
        fit_resize(self, 760, 540)
        self._current_path = None
        self._raw_image = None
        self._placed = False
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(dpx(12), dpx(10), dpx(12), dpx(8))
        layout.setSpacing(dpx(6))

        self._title_label = QLabel("")
        f = QFont()
        f.setPointSize(dpx(11))
        f.setBold(True)
        self._title_label.setFont(f)
        self._title_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self._title_label)

        self._meta_label = QLabel("")
        self._meta_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self._meta_label)

        self._stack = QStackedWidget()
        layout.addWidget(self._stack, stretch=1)

        self._image_label = QLabel()
        self._image_label.setAlignment(Qt.AlignCenter)
        self._image_label.setMinimumSize(QSize(dpx(200), dpx(150)))
        self._stack.addWidget(self._image_label)          # 0: 画像

        self._text_view = QTextEdit()
        self._text_view.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self._text_view.setFont(mono)
        self._text_view.setLineWrapMode(QTextEdit.NoWrap)
        self._text_view.setFocusPolicy(Qt.NoFocus)       # 開いても選択の操作を奪わない
        self._stack.addWidget(self._text_view)            # 1: テキスト・一覧

        self._info_label = QLabel()
        self._info_label.setAlignment(Qt.AlignCenter)
        self._stack.addWidget(self._info_label)           # 2: 情報カード

        foot = QHBoxLayout()
        foot.addStretch(1)
        hint = QLabel("← →　Space / Esc")
        hint.setToolTip(tr("← → で同じフォルダのファイルを順に表示（窓をクリックしてから）。Space または Esc で閉じる。"
                           "開いたまま本体で選択を動かすと内容が付いてくる",
                           "← → shows the other files in the folder (click the window first). Space or Esc closes it. "
                           "Move the selection in the main window and it follows"))
        hint.setObjectName("mfmQuickLookHint")
        foot.addWidget(hint)
        layout.addLayout(foot)

    # ── 公開 ───────────────────────────────────────────────────────────
    def current_path(self) -> str:
        return self._current_path or ""

    def show_for(self, path: str, allow_download: bool = False, title: str = ""):
        """allow_download: クラウドの «オンラインのみ» の中身を読んでよいか（r83）。
        選択に付いていく時は False（選んだだけでダウンロードが走らないように）。"""
        if not path or not os.path.exists(path):
            return
        self._current_path = path
        self._populate(path, allow_download=allow_download, title=title)
        self.update()
        if not self.isVisible():
            from core.compat import QApplication
            prev_focus = QApplication.focusWidget()
            prev_win = QApplication.activeWindow() or (prev_focus.window() if prev_focus is not None else None)
            self._place()
            self.show()
            self.visibility_changed.emit(True)
            # 環境によっては窓が前に出て活性を持っていく。その時は Space を押した
            # 窓（今まで前にいた自分のアプリの窓）へ返す。他のアプリからは奪わない
            # （prev_win は自分のアプリの窓の時だけ値がある）。
            if prev_win is not None and prev_win is not self:
                from core.compat import QTimer
                def _back(w=prev_win, f=prev_focus):
                    try:
                        w.activateWindow()
                        if f is not None:
                            f.setFocus(Qt.OtherFocusReason)
                    except RuntimeError:
                        pass
                _back()
                QTimer.singleShot(0, _back)
        self.raise_()

    def toggle_for(self, path: str, title: str = ""):
        if self.isVisible() and path == self._current_path:
            self.close()
        else:
            self.show_for(path, allow_download=True, title=title)

    # ── 位置 ───────────────────────────────────────────────────────────
    def _place(self):
        if self._placed:
            return
        self._placed = True
        g = None
        try:
            g = self._sm.get("quick_look_geometry", None) if self._sm else None
        except Exception:
            g = None
        from core.compat import QApplication
        if isinstance(g, (list, tuple)) and len(g) == 4:
            x, y, w, h = [int(v) for v in g]
            for sc in QApplication.screens():
                if sc.availableGeometry().contains(x + 40, y + 20):
                    self.setGeometry(x, y, max(w, 320), max(h, 240))
                    return
        top = self.parentWidget().window() if self.parentWidget() else None
        if top is not None:
            fg = top.frameGeometry()
            scr = top.screen().availableGeometry() if hasattr(top, "screen") else None
            x = fg.right() + 8
            if scr is not None and x + self.width() > scr.right():
                x = max(scr.left(), fg.right() - self.width() - 24)
            self.move(x, fg.top() + 60)

    def _remember(self):
        if not self._sm:
            return
        try:
            g = self.geometry()
            self._sm.set("quick_look_geometry", [g.x(), g.y(), g.width(), g.height()])
        except Exception:
            pass

    # ── 中身 ───────────────────────────────────────────────────────────
    def _populate(self, path: str, allow_download: bool = False, title: str = ""):
        p = Path(path)
        ext = p.suffix.lower()
        try:
            st = p.stat()
            when = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            meta = tr("%s　|　更新: %s", "%s  |  Modified: %s") % (_human_size(st.st_size), when)
        except OSError:
            meta = ""
        name = title or p.name
        self._title_label.setText(name)
        self.setWindowTitle("Quick Look — %s" % name)
        self._raw_image = None

        if p.is_dir():
            self._show_folder(path)
            return

        # クラウドの «オンラインのみ» は、選択に付いていく時は中身を読まない（r83）。
        if not allow_download:
            try:
                from core.cloud_state import is_online_only
                if is_online_only(path):
                    self._show_info("☁", tr("オンラインのみ（Space でダウンロードして表示）",
                                            "Online only (press Space to download and show)"), meta)
                    return
            except Exception:
                pass

        try:
            from core import archive_browse as _ab
            is_arc = _ab.is_archive(path)
        except Exception:
            is_arc = False
        if is_arc:
            self._show_archive(path, meta)
            return

        if ext in _IMAGE_EXTS:
            img, full = load_scaled_image(path)
            if img is not None and not img.isNull():
                w, h = full if full[0] else (img.width(), img.height())
                self._meta_label.setText("%d×%d px　|　%s" % (w, h, meta))
                self._raw_image = img
                self._set_scaled_image(img)
                self._stack.setCurrentIndex(0)
                return
            # Qt が読めない形式（EXR 等）は情報カードへ

        if ext == ".ma":
            self._meta_label.setText("Maya ASCII　|　%s　|　%s" % (meta, self._maya_version_text(path)))
            self._text_view.setPlainText(self._read_text_head(path))
            self._stack.setCurrentIndex(1)
            return
        if ext == ".mb":
            self._show_info("🗂", "Maya Binary　%s" % self._maya_version_text(path), meta)
            return
        if ext in _TEXT_EXTS:
            self._meta_label.setText(meta)
            self._text_view.setPlainText(self._read_text_head(path))
            self._stack.setCurrentIndex(1)
            return
        self._show_info("📄", ext.upper().lstrip(".") or tr("ファイル", "File"), meta)

    def _show_folder(self, path: str):
        try:
            names = os.listdir(path)
        except OSError as e:
            self._show_info("📁", tr("フォルダ（読めません）", "Folder (cannot read)"), str(e))
            return
        dirs, files = [], []
        for n in names:
            (dirs if os.path.isdir(os.path.join(path, n)) else files).append(n)
        dirs.sort(key=str.lower)
        files.sort(key=str.lower)
        self._meta_label.setText(tr("フォルダ %d　|　ファイル %d", "Folders %d  |  Files %d") % (len(dirs), len(files)))
        lines = [n + "/" for n in dirs] + list(files)
        more = len(lines) - _FOLDER_LIST_MAX
        text = "\n".join(lines[:_FOLDER_LIST_MAX])
        if more > 0:
            text += "\n" + tr("… ほか %d 件", "… and %d more") % more
        self._text_view.setPlainText(text or tr("（空）", "(empty)"))
        self._stack.setCurrentIndex(1)

    def _show_archive(self, path: str, meta: str):
        """書庫の中身の一覧（r163）。読めない時は理由を出す。"""
        from core import archive_browse as _ab
        try:
            ents = _ab.list_entries(path)
        except Exception as e:
            self._show_info("📦", tr("書庫を読めません", "Cannot read the archive") + "<br><span style='font-size:11px'>%s</span>" % e, meta)
            return
        files = [e for e in ents if not e.is_dir]
        self._meta_label.setText(tr("書庫　ファイル %d　|　%s", "Archive  Files %d  |  %s") % (len(files), meta))
        rows = []
        for e in sorted(ents, key=lambda e: e.name.lower()):
            name = e.name.rstrip("/")
            depth = name.count("/")
            base = name.rsplit("/", 1)[-1]
            if e.is_dir:
                rows.append("%s%s/" % ("    " * depth, base))
            else:
                rows.append("%s%s    %s" % ("    " * depth, base, _human_size(int(getattr(e, "size", 0) or 0))))
        more = len(rows) - _FOLDER_LIST_MAX
        text = "\n".join(rows[:_FOLDER_LIST_MAX])
        if more > 0:
            text += "\n" + tr("… ほか %d 件", "… and %d more") % more
        self._text_view.setPlainText(text or tr("（空）", "(empty)"))
        self._stack.setCurrentIndex(1)

    def _show_info(self, icon: str, kind: str, meta: str):
        self._meta_label.setText(meta)
        self._info_label.setText(
            "%s<div style='font-size:%dpx; margin-top:8px'>%s</div>"
            % (_icon_html(icon), dpx(14), kind))
        self._stack.setCurrentIndex(2)

    def _set_scaled_image(self, img):
        area = self._stack.size()
        pix = QPixmap.fromImage(img).scaled(
            max(area.width() - 16, 100), max(area.height() - 16, 100),
            Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._image_label.setPixmap(pix)

    @staticmethod
    def _read_text_head(path: str) -> str:
        try:
            with open(path, "rb") as f:
                data = f.read(_TEXT_PREVIEW_BYTES)
            text = decode_text(data)
            if len(data) == _TEXT_PREVIEW_BYTES:
                text += "\n\n" + tr("…（先頭 64KB のみ表示）", "… (first 64 KB only)")
            return text
        except OSError as e:
            return tr("（読み込みエラー: %s）", "(read error: %s)") % e

    @staticmethod
    def _maya_version_text(path: str) -> str:
        try:
            from core.maya_version import detect_version_from_file
            ver = detect_version_from_file(path)
            return "Maya %s" % ver if ver else tr("バージョン不明", "unknown version")
        except Exception:
            return tr("バージョン不明", "unknown version")

    # ── イベント ───────────────────────────────────────────────────────
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Escape):
            self.close()
            return
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            self.step(-1 if event.key() == Qt.Key_Left else 1)
            return
        super().keyPressEvent(event)

    # ── ← → で同じフォルダのファイルを順に見る（見られない物・フォルダは飛ばす）──
    @staticmethod
    def is_viewable(path: str) -> bool:
        ext = os.path.splitext(path)[1].lower()
        if ext in _IMAGE_EXTS or ext in _TEXT_EXTS or ext in (".ma", ".mb"):
            return True
        try:
            from core import archive_browse as _ab
            return _ab.is_archive(path)
        except Exception:
            return False

    def sibling(self, delta: int) -> str:
        cur = self._current_path or ""
        folder = os.path.dirname(cur)
        if not cur or not os.path.isdir(folder):
            return ""
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            return ""
        files = [os.path.join(folder, n) for n in names
                 if os.path.isfile(os.path.join(folder, n)) and self.is_viewable(os.path.join(folder, n))]
        if not files:
            return ""
        key = os.path.normcase(cur)
        idx = next((i for i, f in enumerate(files) if os.path.normcase(f) == key), None)
        if idx is None:     # 今のがフォルダや見られない物 → 並びの位置から探す
            after = [i for i, f in enumerate(files) if f.lower() > cur.lower()]
            nxt = after[0] if after else len(files)
            idx = nxt - 1 if delta > 0 else nxt
        # 端まで来たら反対側へ回る（全ツール共通の決まり、2026-12-26）
        got = files[(idx + delta) % len(files)]
        return "" if os.path.normcase(got) == key else got

    def step(self, delta: int):
        p = self.sibling(delta)
        if p:
            self.show_for(p, allow_download=True)

    def resizeEvent(self, event):
        if self._stack.currentIndex() == 0 and self._raw_image is not None:
            self._set_scaled_image(self._raw_image)
        super().resizeEvent(event)

    def hideEvent(self, event):
        self._remember()
        self.visibility_changed.emit(False)
        super().hideEvent(event)
