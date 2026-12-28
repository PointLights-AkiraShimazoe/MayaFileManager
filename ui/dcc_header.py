# -*- coding: utf-8 -*-
"""
ヘッダの DCC ブロック（r67、ユーザーのスケッチ準拠）
=====================================================

メニューバー中央に 2 段で配置する:

    上段: [Maya バージョン] [M] [◯━━ スイッチ ━━◯] [b] [Blender バージョン]
    下段: [接続中 Maya    ] [⟳]   [   起動   ]     [🗖] [接続中 Blender   ]
    （裏起動がオンの時は、接続中 Maya の左隣に、待機の状態と負荷が出る）

右端（別ブロック、2段重ね）: [クリック動作アイコン][コンボ] / [D&D アイコン][コンボ]

アイコンは resources/icons/hdr_*.png（ChatGPT でデザイン）。無ければ文字で代替。
M / b は «ブランドロゴではなく» 本ツール独自の文字バッジ（ロゴの再現はしない）。
色は theme_engine のトークン（#mfmDccBlock 系）で付ける。
"""
from core.diag import swallow as _swallow  # r112

import os

from core.compat import (
    Qt, Signal, QWidget, QGridLayout, QHBoxLayout, QLabel, QComboBox,
    QToolButton, QPushButton, QSize, QIcon, QPainter, QColor, QSizePolicy,
    QRect, QPixmap, QPen,
)
from core.i18n import LANG_MODES, lang_items, tr
from core.line_icons import face
from core.own_theme import current_mode, get_colors, qss_vars, switch_colors
from core.compat import QtWidgets
from core.ui_scale import Dpx, dcss, dpx
from ui.elide_combo import ElideCombo
from ui.maya_standby import StandbyChip, _shape_icon

_ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "resources", "icons")


_ICON_CACHE = {}

# 帯の寸法（100% の時の px）。左・中央・右のまとまりは、どれもこの高さの行 2 つ
ROW_H, ROW_GAP, ITEM_GAP, BTN = 30, 6, 5, 30


def block_h() -> int:
    """行 2 つと、その間。"""
    return dpx(ROW_H) * 2 + dpx(ROW_GAP)


def _two_rows(g):
    """まとまりの格子を、高さの決まった行 2 つにする。余白は帯（_HeaderRow）が持つ。"""
    g.setContentsMargins(0, 0, 0, 0)
    g.setHorizontalSpacing(dpx(ITEM_GAP))
    g.setVerticalSpacing(dpx(ROW_GAP))
    for i in (0, 1):
        g.setRowMinimumHeight(i, dpx(ROW_H))
        g.setRowStretch(i, 1)


class _PopupCombo(ElideCombo):
    """ヘッダ用コンボ（r71）: 本体は固定幅のまま、展開リストは «項目の文字幅» と
    «項目数» に合わせて広げる（固定幅 196px のままだと接続一覧の
    「Maya 2027 — scene.ma (:20261)」が途中で切れ、1行の高さも潰れて
    «全然見えない» と指摘された）。"""

    def showPopup(self):
        view = self.view()
        try:
            fm = view.fontMetrics()
            w = max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())),
                    default=0)
            view.setMinimumWidth(max(self.width(), w + dpx(40)))
            rows = max(1, min(self.count(), self.maxVisibleItems()))
            rh = max(view.sizeHintForRow(0), dpx(22))
            view.setMinimumHeight(rows * rh + dpx(6))
        except Exception as _e:
            _swallow(_e, "ui/dcc_header.py:49 showPopup")
        super().showPopup()


def _header_icon_rgb():
    """埋め込みアイコンの線の色 (r, g, b)。None ＝ 従来の淡い色（ダーク用）。
    r148（2026-11-18）: 色を 1 色に固定していたため、ライトでは面に溶けて
    見えなかった（ユーザー報告）。ライトはテーマの文字色で描く。
    ダークは見た目を変えないよう従来の色のまま。"""
    try:
        if current_mode() == "light":
            c = QColor(qss_vars().get("on_surface", "#2b2b36"))
            if c.isValid():
                return (c.red(), c.green(), c.blue())
    except Exception as _e:
        _swallow(_e, "ui/dcc_header.py _header_icon_rgb")
    return None


# 操作のアイコンは他の画面と同じ線の絵（M / b のバッジだけ埋め込みの絵を使う）
_HEADER_LINE = {"launch": "play", "refresh": "refresh", "front": "front",
                "note": "note", "click": "click", "dnd": "dnd"}


def header_icon(stem: str) -> QIcon:
    """resources/icons/hdr_<stem>.png があればそれ、無ければ core/hdr_icons.py の
    埋め込みデータ（ChatGPT デザイン、24px アルファ）から生成。どちらも無ければ空。
    埋め込みデータはテーマの色で描くので、覚えておく単位は «名前＋色»
    （モードを切り替えた後に前のモードの絵を使い回さない）。"""
    name = _HEADER_LINE.get(stem)
    if name:
        from core.line_icons import icon
        return icon(name, 18, qss_vars()["on_primary"] if stem == "launch" else "")
    rgb = _header_icon_rgb()
    key = (stem, rgb, dpx(24))
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    p = os.path.join(_ICON_DIR, "hdr_%s.png" % stem)
    ic = QIcon(p) if os.path.isfile(p) else QIcon()
    if ic.isNull():
        try:
            from core.hdr_icons import make_pixmap
            pm = make_pixmap(stem, dpx(24), rgb)
            if pm is not None and not pm.isNull():
                ic = QIcon(pm)
        except Exception:
            ic = QIcon()
    _ICON_CACHE[key] = ic
    return ic


def keep_width(b, px: int):
    """アイコンのボタンを px（100% の時の値）より細くしない。

    全体の QSS の QToolButton { min-width: 0 } は setFixedSize の最小を打ち消すので、
    幅が足りないと 8px まで潰れてアイコンが消えていた（2026-12-26）。"""
    # 引く分は、全体の QSS の左右の余白 3px と枠 1px
    b.setStyleSheet("QToolButton{min-width:%dpx;}" % (dpx(px) - dpx(3) * 2 - 2))


def _icon_button(stem: str, fallback_text: str, tip: str, size: int = BTN) -> QToolButton:
    b = QToolButton()
    keep_width(b, size)
    size = dpx(size)
    ic = header_icon(stem)
    if not ic.isNull():
        b.setIcon(ic)
        b.setIconSize(QSize(size - dpx(12), size - dpx(12)))
    else:
        b.setText(fallback_text)
    b.setToolTip(tip)
    b.setFixedSize(size, size)
    b.setCursor(Qt.PointingHandCursor)
    return b


def app_icon_for(exe_path) -> QIcon:
    """インストール済み DCC の実行ファイルから «正式なアプリアイコン» を取り出す
    （OS のシェルが exe に埋め込まれたアイコンを返す。ロゴを描くのではなく、
    ユーザーの PC にあるアプリ自身のアイコンを表示する）。無ければ空。"""
    try:
        if not exe_path:
            return QIcon()
        from core.compat import QtWidgets, QtCore
        p = str(exe_path)
        # r76: Microsoft Store 版（WindowsApps / アプリ実行エイリアス）はシェルの
        # アイコン取得（SHGetFileInfo、描画時に遅延実行）がパッケージ解決で
        # 固まり、mayapy ではプロセスごと落ちた（2026-09-16 実機: 起動直後に
        # 1.5 秒停止 → access violation）。文字バッジのままにする。
        if "windowsapps" in p.lower():
            return QIcon()
        if not os.path.isfile(p):
            return QIcon()
        prov = QtWidgets.QFileIconProvider()
        ic = prov.icon(QtCore.QFileInfo(p))
        if ic is None or ic.isNull():
            return QIcon()
        # 遅延エンジンをここで確定させる（描画中に初めてシェルへ行かせない）。
        # 取れなければ文字バッジに戻す。
        pm = ic.pixmap(dpx(18), dpx(18))
        if pm.isNull():
            return QIcon()
        out = QIcon()
        out.addPixmap(pm)
        return out
    except Exception:
        return QIcon()


# ---------------------------------------------------------------------------
# DCC のアプリアイコン（右クリックメニュー等から使う共有の入口）— r125
# ---------------------------------------------------------------------------
# 右クリックメニューは «Maya で開く» のようにアプリ名を書いていたが、5 項目とも
# 同じ語が並んで読みにくかった（ユーザー指示 2026-10-06:「Maya という表記を
# なくし、アイコンで示して、テキストは端的な単語に」）。アプリの区別は
# アイコンだけが担うので、«必ず何かが出る» ことが要件になる。順に:
#   1) インストール済み exe に埋め込まれた正式アイコン（ヘッダのバッジと同じ）
#   2) resources/icons/app_<dcc>.png（ユーザーが置いた画像）
#   3) 本ツールで描く文字バッジ（M / B）… ロゴの再現はしない
_DCC_EXE = {}            # "maya" / "blender" -> exe パス
_DCC_ICON_CACHE = {}

# 3) のバッジ色。ロゴではなく «そのアプリを指す印» として使う控えめな色。
_DCC_BADGE = {"maya": ("#1E8E8A", "M"), "blender": ("#E87D0D", "B")}


def set_dcc_exe_paths(maya_exe=None, blender_exe=None):
    """インストール済み DCC の exe を覚える（アイコン取得に使う）。"""
    changed = False
    for dcc, exe in (("maya", maya_exe), ("blender", blender_exe)):
        if _DCC_EXE.get(dcc) != exe:
            _DCC_EXE[dcc] = exe
            changed = True
    if changed:
        _DCC_ICON_CACHE.clear()


def _letter_badge(dcc: str) -> QIcon:
    color, letter = _DCC_BADGE.get(dcc, ("#808080", "?"))
    try:
        from core.compat import QPixmap
        n = dpx(18)
        pm = QPixmap(n, n)
        pm.fill(QColor(0, 0, 0, 0))
        pt = QPainter(pm)
        try:
            pt.setRenderHint(QPainter.Antialiasing, True)
            pt.setPen(Qt.NoPen)
            pt.setBrush(QColor(color))
            pt.drawRoundedRect(0, 0, n, n, dpx(4), dpx(4))
            f = pt.font()
            f.setBold(True)
            f.setPixelSize(dpx(12))
            pt.setFont(f)
            pt.setPen(QColor("#ffffff"))
            pt.drawText(pm.rect(), Qt.AlignCenter, letter)
        finally:
            pt.end()
        return QIcon(pm)
    except Exception:
        return QIcon()


def dcc_app_icon(dcc: str) -> QIcon:
    """その DCC を表すアイコン。**必ず空でないものを返す**（上記 1→2→3）。"""
    dcc = "blender" if dcc == "blender" else "maya"
    ic = _DCC_ICON_CACHE.get(dcc)
    if ic is not None:
        return ic
    ic = app_icon_for(_DCC_EXE.get(dcc))
    if ic.isNull():
        p = os.path.join(_ICON_DIR, "app_%s.png" % dcc)
        if os.path.isfile(p):
            ic = QIcon(p)
    if ic.isNull():
        ic = _letter_badge(dcc)
    _DCC_ICON_CACHE[dcc] = ic
    return ic


# ---------------------------------------------------------------------------
# メニューのアイコン列を揃える（r142）
# ---------------------------------------------------------------------------
# ユーザー指摘 2026-10-08:
#   「この maya のアイコンの場所のルールだとすると、Perforce のロゴも
#     Maya のロゴと同じ列にあるのが正しいと思います。」
#
# 原因: DCC の項目だけが setIcon() で «本物のアイコン列» を使い、
# 残りは絵文字を «テキストの頭» に置いていた。QMenu はアイコン列を
# 常に確保するので、絵文字はその分だけ右へずれて並んでいた。
# 全部を setIcon() に揃えれば列が一本になる。

_GLYPH_ICON_CACHE = {}


def glyph_icon(ch: str, size: int = 18) -> QIcon:
    """文字（絵文字含む）をアイコンにする。色はテーマの本文色。"""
    from core import line_icons
    if ch in line_icons.GLYPHS:              # 線のアイコンがあるものはそちら
        return line_icons.icon(ch, size)
    size = dpx(size)
    key = (ch, size)
    hit = _GLYPH_ICON_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        from core.compat import QPixmap
        color = qss_vars().get("on_surface", "#dddddd")
        pm = QPixmap(size, size)
        pm.fill(QColor(0, 0, 0, 0))
        pt = QPainter(pm)
        try:
            pt.setRenderHint(QPainter.Antialiasing, True)
            f = pt.font()
            f.setPixelSize(max(10, int(size * 0.8)))
            pt.setFont(f)
            pt.setPen(QColor(color))
            pt.drawText(pm.rect(), Qt.AlignCenter, ch)
        finally:
            pt.end()
        ic = QIcon(pm)
    except Exception:
        ic = QIcon()
    _GLYPH_ICON_CACHE[key] = ic
    return ic


# 外部サービス連携の exe（アイコンの出所）。detect() が見つけたものを入れる。
_INTEG_EXE = {}
_INTEG_ICON_CACHE = {}
# exe が無いときの代替グリフ（ロゴの再現はしない）
_INTEG_GLYPH = {"p4": "\u2387", "git": "\u2387", "svn": "\u2387",
                "cloud": "\u2601"}


def set_integration_exe(key: str, exe) -> None:
    if exe and _INTEG_EXE.get(key) != exe:
        _INTEG_EXE[key] = exe
        _INTEG_ICON_CACHE.pop(key, None)


def integration_icon(key: str) -> QIcon:
    """連携先を表すアイコン。**必ず空でないものを返す**。

    Maya / Blender と同じ仕組みで、まずインストール済み exe（Perforce なら
    p4v.exe）に埋め込まれた正式アイコンを使う。無ければ文字へ落とす。"""
    ic = _INTEG_ICON_CACHE.get(key)
    if ic is not None:
        return ic
    exe = _INTEG_EXE.get(key)
    if exe is None and key.startswith("cloud:"):
        try:
            from core.integrations.cloud_provider import service_app_exe
            exe = service_app_exe(key.split(":", 1)[1])
        except Exception:
            exe = None
    ic = app_icon_for(exe)
    if ic.isNull() and key.startswith("cloud:"):
        key_glyph = "cloud"
    else:
        key_glyph = key
    if ic.isNull():
        p = os.path.join(_ICON_DIR, "app_%s.png" % key_glyph)
        if os.path.isfile(p):
            ic = QIcon(p)
    if ic.isNull():
        ic = glyph_icon(_INTEG_GLYPH.get(key_glyph, "\u2387"))
    _INTEG_ICON_CACHE[key] = ic
    return ic


class PrefsBlock(QWidget):
    """表示言語とテーマのプルダウン（r134）。

    メニューバーの **真下の空き** に置く（ユーザー指示 2026-10-08）。
    設定ダイアログにも同じ項目があるが、書き込む設定キーは同じなので
    どちらから変えても矛盾しない。"""

    language_changed = Signal(str)     # "system" / "ja" / "en"
    theme_changed = Signal(str)        # "system" / "light" / "dark"

    LANGS = LANG_MODES                 # 保存値（core/i18n.py）
    THEMES = ("system", "light", "dark")

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(dpx(6))
        self.lang = ElideCombo(self)
        self.lang.addItems([label for label, _v in lang_items()])
        self.lang.setToolTip(tr("表示言語", "UI language"))
        self.theme = ElideCombo(self)
        self.theme.addItems([tr("システム", "System"),
                             tr("ライト", "Light"), tr("ダーク", "Dark")])
        self.theme.setToolTip(tr("テーマ", "Theme"))
        for cap, cb in ((tr("言語", "Lang"), self.lang),
                        (tr("テーマ", "Theme"), self.theme)):
            if cb is self.theme:
                lay.addSpacing(dpx(6))            # 見出しは自分の欄に寄せ、隣の欄とは離す
            lb = QLabel(cap, self)
            lb.setObjectName("mfmPrefsCaption")
            lay.addWidget(lb, 0)
            cb.setMinimumWidth(dpx(92))
            lay.addWidget(cb, 0)
        lay.addStretch(1)
        try:
            v = qss_vars()
            self.setStyleSheet(
                dcss("#mfmPrefsCaption{color:%(on_surface_dim)s;"
                "font-size:%(label_px)spx;background:transparent;}"
                "QComboBox{font-size:%(label_px)spx;}" % v))
        except Exception:
            pass
        self.lang.currentIndexChanged.connect(
            lambda i: self.language_changed.emit(
                self.LANGS[i] if 0 <= i < len(self.LANGS) else "system"))
        self.theme.currentIndexChanged.connect(
            lambda i: self.theme_changed.emit(
                self.THEMES[i] if 0 <= i < len(self.THEMES) else "system"))

    def set_values(self, language: str, theme: str):
        """シグナルを出さずに表示だけ合わせる（起動時・設定画面からの反映）。"""
        for cb, vals, cur in ((self.lang, self.LANGS, language),
                              (self.theme, self.THEMES, theme)):
            try:
                i = vals.index(cur)
            except ValueError:
                i = 0
            cb.blockSignals(True)
            cb.setCurrentIndex(i)
            cb.blockSignals(False)


def _lead_icon(kind: str, color: str, size: int = 16) -> QIcon:
    """ヘッダ左端のアイコン（pin / compact / expand / dir:xx）。絵は core/line_icons.py。"""
    from core.line_icons import icon
    return icon(kind, size, color)


class LeadBlock(QWidget):
    """メニューバーの «左隣» に置く 2 つのトグル（r145、ユーザー指示 2026-10-09）。

    - 最前面表示: すべてのウィンドウの上に出す／やめる
    - コンパクトモード: Maya の上に小さく置いて、マウスオーバーで開く

    ここは «状態を持たない» 見た目だけの部品。実際の切り替えは MainWindow 側。
    """

    always_on_top_toggled = Signal(bool)
    compact_toggled = Signal(bool)
    open_dir_changed = Signal(str)

    # 押すたび 右下 → 左下 → 左上 → 右上 → 右下 …（指示 2026-10-09）
    DIRS = ("dr", "dl", "ul", "ur")
    DIR_LABELS = {"dr": ("右下", "down-right"), "dl": ("左下", "down-left"),
                  "ul": ("左上", "up-left"), "ur": ("右上", "up-right")}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mfmLeadBlock")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(dpx(ITEM_GAP))
        try:
            col = qss_vars()["on_surface_variant"]
        except Exception:
            col = ""
        self.top_btn = QToolButton(self)
        self.top_btn.setObjectName("mfmLeadToggle")
        self.top_btn.setCheckable(True)
        self.top_btn.setIcon(_lead_icon("pin", col))
        self.top_btn.setIconSize(QSize(dpx(16), dpx(16)))
        self.top_btn.setToolTip(tr("最前面に表示（すべてのウィンドウの上）",
                                   "Always on top (above every window)"))
        self.top_btn.toggled.connect(self.always_on_top_toggled.emit)

        self.compact_btn = QToolButton(self)
        self.compact_btn.setObjectName("mfmLeadToggle")
        # r145: 押しっぱなしのトグル。今がコンパクトかどうかが «光っているか»
        # で分かる（ユーザー指摘 2026-10-09: 今の状態が分からない）。
        self.compact_btn.setCheckable(True)
        self.compact_btn.setIcon(_lead_icon("compact", col))
        self.compact_btn.setIconSize(QSize(dpx(16), dpx(16)))
        self.compact_btn.setToolTip(tr(
            "コンパクトモード（小さく畳んで、マウスを乗せると開く）",
            "Compact mode (shrink to a puck; hover to open)"))
        self.compact_btn.toggled.connect(self.compact_toggled.emit)
        # r146（ユーザー報告 2026-10-21「押した記憶が無いのにコンパクトモードが
        # 解除されている」）: トグルはキーボードの焦点を持たない。焦点が
        # 乗った状態で Space / Enter を押すと（Quick Look や決定のつもりで）
        # トグルが切り替わる。マウスでしか押せないようにする。
        self.top_btn.setFocusPolicy(Qt.NoFocus)
        self.compact_btn.setFocusPolicy(Qt.NoFocus)

        self._dir = "dr"
        self._dir_col = col
        self.dir_btn = QToolButton(self)
        self.dir_btn.setFocusPolicy(Qt.NoFocus)
        self.dir_btn.setObjectName("mfmLeadToggle")
        self.dir_btn.setIconSize(QSize(dpx(16), dpx(16)))
        self.dir_btn.clicked.connect(lambda _c=False: self._cycle_dir())
        self._apply_dir_look()

        for b in (self.top_btn, self.compact_btn, self.dir_btn):
            keep_width(b, BTN)
            b.setFixedSize(dpx(BTN), dpx(BTN))
            b.setCursor(Qt.PointingHandCursor)
            lay.addWidget(b, 0)
        try:
            self.setStyleSheet(dcss("#mfmLeadBlock{background:transparent;}"))
        except Exception:
            pass

    def set_always_on_top(self, on: bool):
        """シグナルを出さずに見た目だけ合わせる。"""
        self.top_btn.blockSignals(True)
        self.top_btn.setChecked(bool(on))
        self.top_btn.blockSignals(False)

    def set_compact(self, on: bool):
        """シグナルを出さずに見た目だけ合わせる（r145）。"""
        self.compact_btn.blockSignals(True)
        self.compact_btn.setChecked(bool(on))
        self.compact_btn.blockSignals(False)

    # ── 開く向き（r145）────────────────────────────────────────────
    def open_dir(self) -> str:
        return self._dir

    def set_open_dir(self, d: str, notify: bool = False):
        self._dir = d if d in self.DIRS else "dr"
        self._apply_dir_look()
        if notify:
            self.open_dir_changed.emit(self._dir)

    def _cycle_dir(self):
        i = self.DIRS.index(self._dir) if self._dir in self.DIRS else 0
        self.set_open_dir(self.DIRS[(i + 1) % len(self.DIRS)], notify=True)

    def _apply_dir_look(self):
        self.dir_btn.setIcon(_lead_icon("dir:" + self._dir, self._dir_col))
        ja, en = self.DIR_LABELS.get(self._dir) or self.DIR_LABELS["dr"]
        self.dir_btn.setToolTip(tr(
            "コンパクトから開く向き: %s（押すと右下→左下→左上→右上）",
            "Compact opens toward: %s (click to cycle)") % tr(ja, en))


class _HeaderRow(QWidget):
    """ヘッダ行の手動レイアウト（r69）: メニューは左端、動作ブロックは右端、
    DCC ブロックは «起動ボタンがウィンドウの中央に来る» 位置に置く。
    QHBoxLayout の伸縮では左右の幅差で中央がずれるため自前で配置する。

    r134: メニューバーの真下は元々空いているので、そこに言語・テーマの
    プルダウンを置く。左・中央・右のどれも、同じ高さの行 2 つでできている。"""

    def __init__(self, menubar, dcc_block, action_block, parent=None,
                 prefs_block=None, lead_block=None):
        super().__init__(parent)
        self._mb, self._dcc, self._act = menubar, dcc_block, action_block
        self._prefs = prefs_block
        self._lead = lead_block          # r145: メニューバーの左隣
        for w in (menubar, dcc_block, action_block, prefs_block, lead_block):
            if w is None:
                continue
            w.setParent(self)
            w.show()
        chip = dcc_block.standby_chip             # オン/オフで DCC の幅を変えないよう、帯に直に置く
        shown = not chip.isHidden()               # 親を替えると隠れるので、出す・出さないを元へ戻す
        chip.setParent(self)
        chip.setVisible(shown)

    def _lead_w(self):
        """左端の印の幅（メニューとの間も含む）。"""
        return self._lead.sizeHint().width() + dpx(ITEM_GAP) if self._lead is not None else 0

    GAP = Dpx(12)                        # まとまりの間
    SIDE = Dpx(10)                       # 帯の左右の余白
    PAD = Dpx(6)                         # 帯の上下の余白

    def _left_width(self, minimum=False):
        """左ブロック（メニューバー／言語・テーマ）の幅。"""
        f = (lambda w: w.minimumSizeHint().width()) if minimum \
            else (lambda w: w.sizeHint().width())
        w = self._lead_w() + f(self._mb)
        if self._prefs is not None:
            w = max(w, self._prefs.sizeHint().width())    # 言語・テーマは縮めない
        return w

    def _wraps(self, W):
        """1 段に並べるとメニューや部品が欠ける幅か（2 段に折り返す）。"""
        return W - self.SIDE * 2 < (self._left_width() + self._dcc.minimumSizeHint().width()
                                    + self._act.minimumSizeHint().width() + self.GAP * 2)

    def _act_below(self, W):
        """2 段にしてもメニューと動作が並び切らない幅か（動作も下の段へ送る）。"""
        return self._wraps(W) and W - self.SIDE * 2 < self._left_width() + self._act.sizeHint().width() + self.GAP

    def _stacks(self, W):
        """Update が出ていて、下の段に DCC と動作が並び切らない幅か（動作だけの段を挟む）。

        出ていない時は並び切る。いつも見ると、窓の最小の高さまで 1 段ぶん増える。"""
        upd = getattr(self._act, "update_btn", None)
        return upd is not None and not upd.isHidden() and self._act_below(W) and W - self.SIDE * 2 < (
            self._dcc.minimumSizeHint().width() + self._act.minimumSizeHint().width() + self.GAP)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, W):
        bands = 3 if self._stacks(W) else 2 if self._wraps(W) else 1
        return self.PAD * 2 + block_h() * bands + dpx(ROW_GAP) * (bands - 1)

    def sizeHint(self):
        w = (self._left_width() + self._dcc.sizeHint().width()
             + self._act.sizeHint().width() + self.GAP * 2 + self.SIDE * 2)
        return QSize(w, self.heightForWidth(self.width() if self.isVisible() else w))

    def minimumSizeHint(self):
        """r144: 窓を細くできるように、幅は «2 段に折り返して詰めた» 分だけ求める
        （ユーザー指摘 2026-10-08「もう半分くらいは細くなってもUI的には大丈夫では」）。"""
        w = max(self._left_width(),
                self._dcc.minimumSizeHint().width() + self._act.minimumSizeHint().width() + self.GAP)
        return QSize(max(dpx(320), w + self.SIDE * 2), 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def showEvent(self, e):
        super().showEvent(e)
        self._act.align_right()
        self._relayout()

    def _relayout(self):
        """左にメニュー、右端に動作、中央に DCC。幅が足りない時は DCC を下の段へ送る。

        どのまとまりも «行 2 つ» で同じ高さ（block_h）なので、上端をそろえれば行の中心もそろう。
        1 段のまま縮めると、アイコンが潰れて部品が重なった（2026-12-26、Maya の中の
        窓で確認）。折り返せば、狭い窓でも全部見えて押せる。"""
        gap, x0 = self.GAP, self.SIDE
        W = self.width() - x0 * 2                 # 余白の内側の幅
        wrap, below, stack = (f(self.width()) for f in (self._wraps, self._act_below, self._stacks))
        below = below and not stack
        bh, rh, step = block_h(), dpx(ROW_H), block_h() + dpx(ROW_GAP)
        y1 = self.PAD                             # メニューの段
        y2 = y1 + step * (2 if stack else 1 if wrap else 0)                 # DCC の段
        ya = y1 + step if below or stack else y1                            # 動作の段
        mbs, ds, as_ = self._mb.sizeHint(), self._dcc.sizeHint(), self._act.sizeHint()
        lw = self._lead_w()
        if self._lead is not None:
            self._lead.setGeometry(x0, y1, lw - dpx(ITEM_GAP), rh)
        ps_w = 0
        if self._prefs is not None:
            ps_w = self._prefs.sizeHint().width()
            self._prefs.setGeometry(x0, y1 + rh + dpx(ROW_GAP), ps_w, rh)
        # 右端のブロック。左を優先し、残りに合わせて縮む
        left = self._left_width()
        dcc_min = 0 if wrap else self._dcc.minimumSizeHint().width() + gap
        if below:
            left, dcc_min = 0, self._dcc.minimumSizeHint().width()
        elif stack:
            left = 0
        aw = max(self._act.minimumSizeHint().width(),
                 min(as_.width(), W - left - dcc_min - gap))
        self._act.setGeometry(x0 + W - aw, ya, aw, bh)
        # メニューが入り切らない時だけ縮める（隠れた項目は Qt が » にまとめる）
        mw = max(0, min(mbs.width(), W - lw - (0 if below or stack else aw + gap)))
        mh = min(rh, mbs.height())
        self._mb.setGeometry(x0 + lw, y1 + (rh - mh) // 2, mw, mh)
        left = max(lw + mw, ps_w)
        room = W - aw - gap if below else W if wrap else W - left - aw - gap * 2
        dmin = self._dcc.minimumSizeHint().width()
        dw = max(dmin, min(ds.width(), room))
        for _i in range(2):
            # 起動ボタンの中心を窓の中央に合わせる（DCC ブロック内での起動ボタン位置を引く）
            self._dcc.resize(dw, bh)
            self._dcc.layout().activate()
            lb = self._dcc.launch_btn
            launch_cx = lb.x() + lb.width() // 2
            x = W // 2 - launch_cx
            lo, hi = (0, W - dw - (aw + gap if below else 0)) if wrap else (left + gap, W - aw - gap - dw)
            over = max(lo - x, x - hi)
            if wrap or over <= 0 or dw <= dmin:
                break
            dw = max(dmin, dw - over * 2)         # 中央に置けないほど広い時は、欄を縮める（左右の欄は同じ幅で縮む）
        x = max(0, lo, min(x, hi))
        self._dcc.setGeometry(x0 + x, y2, dw, bh)
        # 裏起動の表示は «接続中の Maya» の欄の左隣。空いている所に出すだけで、ほかの部品は動かさない
        conn = self._dcc.maya_conn
        right = x0 + x + conn.x() - dpx(ITEM_GAP)
        self._dcc.standby_chip.place(right, y2 + rh + dpx(ROW_GAP), rh,
                                     right - (x0 if wrap else x0 + ps_w + gap))


class DccSwitch(QWidget):
    """Maya ⇔ Blender の切替（丸いノブが左右へ動くピル）。
    クリックで反転。value: "maya"（左）/ "blender"（右）。

    r88: «ON/OFF スイッチ» に見えないようにする（ユーザー指摘: Maya=OFF、
    Blender=ON に見える）。これは二者択一のセレクタなので、
      - トラックの色は左右どちらでも同じ（右側だけ色が付く、をやめた）
      - ノブはどちら側でも同じアクセント色
    にして «位置» だけで選択を示す。どちらが選ばれているかは左右の
    M / B バッジの強調でも分かる。"""

    changed = Signal(str)

    def __init__(self, value="maya", parent=None):
        super().__init__(parent)
        self._value = "blender" if value == "blender" else "maya"
        self.setFixedSize(dpx(46), dpx(22))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("操作対象の DCC を切り替え（Maya ⇔ Blender）。\n"
                           "fbx/obj/abc/usd 等の共通形式は選択中の DCC へ送ります。",
                           "Switch target DCC (Maya ⇔ Blender). Interchange formats "
                           "go to the selected DCC."))
        # 色はテーマトークン（theme_engine.switch_colors）から。無ければ既定
        try:
            self._colors = switch_colors()
        except Exception:
            c = get_colors("dark")
            self._colors = {"track": c["surface"], "knob": c["primary"],
                            "border": c["outline"], "tick": c["on_surface_dim"]}

    def value(self) -> str:
        return self._value

    def set_value(self, v: str, emit: bool = True):
        v = "blender" if v == "blender" else "maya"
        if v == self._value:
            return
        self._value = v
        self.update()
        if emit:
            self.changed.emit(v)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.set_value("maya" if self._value == "blender" else "blender")
            e.accept()
        else:
            super().mousePressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            r = self.rect().adjusted(1, 1, -1, -1)
            right = self._value == "blender"
            # トラックは左右どちらでも同じ色（ON/OFF の含意を持たせない）
            p.setPen(QColor(self._colors["border"]))
            p.setBrush(QColor(self._colors["track"]))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            d = r.height() - dpx(4)
            # 反対側の «止まり位置» に小さな点を打ち、2 択であることを示す
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._colors.get("tick", self._colors["border"])))
            dot = dpx(4)
            cy = r.center().y() - dot / 2 + 1
            other_cx = (r.left() + 2 + d / 2) if right else (r.right() - 1 - d / 2)
            p.drawEllipse(int(other_cx - dot / 2), int(cy), dot, dot)
            # ノブ（どちら側でも同じアクセント色）
            x = (r.right() - d - 1) if right else (r.left() + dpx(2))
            p.setBrush(QColor(self._colors["knob"]))
            p.drawEllipse(x, r.top() + dpx(2), d, d)
        finally:
            p.end()


class DccHeader(QWidget):
    """2段の DCC ブロック。値の保持は MainWindow 側（このクラスは部品を並べて
    シグナルを出すだけ）。"""

    dcc_changed = Signal(str)          # "maya" / "blender"
    maya_setup_requested = Signal()    # Maya の起動設定を開く（r119）
    launch_requested = Signal()        # 選択中 DCC の起動
    refresh_requested = Signal()       # 両方の接続一覧を更新
    front_requested = Signal()         # 選択中 DCC を最前面へ

    def __init__(self, dcc="maya", parent=None):
        super().__init__(parent)
        self.setObjectName("mfmDccBlock")
        self.setAttribute(Qt.WA_StyledBackground, True)
        g = QGridLayout(self)
        _two_rows(g)

        # 上段
        self.maya_ver = _PopupCombo()
        _elastic_width(self.maya_ver, 92, 196)
        self.maya_ver.setToolTip(tr("起動する Maya のバージョン", "Maya version to launch"))
        self.maya_badge = _icon_button("maya", "M", tr("Maya を操作対象にする", "Target Maya"))
        self.maya_badge.setObjectName("mfmDccBadge")
        self.switch = DccSwitch(dcc)
        self.blender_badge = _icon_button("blender", "b",
                                          tr("Blender を操作対象にする", "Target Blender"))
        self.blender_badge.setObjectName("mfmDccBadge")
        self.blender_ver = _PopupCombo()
        _elastic_width(self.blender_ver, 92, 196)
        self.blender_ver.setToolTip(tr("起動する Blender のバージョン", "Blender version to launch"))
        # Maya の起動設定（バージョン＋引数＋表示名）をここから開く。
        # r119 はスイッチのすぐ右に置いていたが、r146 で «Maya バージョンの
        # 左» へ移す（ユーザー指示 2026-10-13）。中央の [M][切替][b] は
        # «どちらを操作するか» のかたまりで、起動設定は Maya 側の持ち物。
        # かたまりの中に混ぜると、どちらに属する設定なのか読み取れない。
        self.maya_setup_btn = _icon_button(
            "note", "🗒",
            tr("Maya の起動設定（バージョン・引数・表示名）",
               "Maya launch settings (version, arguments, display name)"))
        self.maya_setup_btn.setObjectName("mfmDccBadge")
        self.maya_setup_btn.clicked.connect(self.maya_setup_requested.emit)
        g.addWidget(self.maya_setup_btn, 0, 0, Qt.AlignCenter)
        g.addWidget(self.maya_ver, 0, 1)
        g.addWidget(self.maya_badge, 0, 2, Qt.AlignCenter)
        g.addWidget(self.switch, 0, 3, Qt.AlignCenter)
        g.addWidget(self.blender_badge, 0, 4, Qt.AlignCenter)
        g.addWidget(self.blender_ver, 0, 5)

        for c in (1, 5):                          # Maya と Blender の欄は同じ幅
            g.setColumnStretch(c, 1)

        # 下段
        self.maya_conn = self._conn_combo(tr("接続中の Maya", "Connected Maya"))
        self.refresh_btn = _icon_button("refresh", "⟳",
                                        tr("起動済みの Maya / Blender を再スキャン",
                                           "Rescan running Maya / Blender"))
        self._launching = None
        self.launch_btn = QPushButton()
        self.launch_btn.setObjectName("mfmLaunchCta")
        lic = header_icon("launch")
        if not lic.isNull():
            self.launch_btn.setIcon(lic)
            self.launch_btn.setIconSize(QSize(dpx(18), dpx(18)))
        else:
            face(self.launch_btn, "▶")
        self.launch_btn.setFixedSize(dpx(52), dpx(28))
        self.launch_btn.setCursor(Qt.PointingHandCursor)
        self.front_btn = _icon_button("front", "🗖",
                                      tr("接続中の DCC を最前面に表示",
                                         "Bring the connected DCC to front"))
        self.blender_conn = self._conn_combo(tr("接続中の Blender", "Connected Blender"))
        # 接続中の欄は、バージョンの欄と両端をそろえる。左の空きは裏起動の表示の場所
        g.addWidget(self.maya_conn, 1, 1)
        g.addWidget(self.refresh_btn, 1, 2, Qt.AlignCenter)
        g.addWidget(self.launch_btn, 1, 3, Qt.AlignCenter)
        g.addWidget(self.front_btn, 1, 4, Qt.AlignCenter)
        g.addWidget(self.blender_conn, 1, 5)
        # 裏起動の表示（オンの時だけ出る）。接続中の Maya の欄の左隣。置く場所は _HeaderRow が決める
        self.standby_chip = StandbyChip(self)

        # 配線
        self.switch.changed.connect(self._on_switch)
        self.maya_badge.clicked.connect(lambda _c=False: self.switch.set_value("maya"))
        self.blender_badge.clicked.connect(lambda _c=False: self.switch.set_value("blender"))
        self.launch_btn.clicked.connect(lambda _c=False: self.launch_requested.emit())
        self.refresh_btn.clicked.connect(lambda _c=False: self.refresh_requested.emit())
        self.front_btn.clicked.connect(lambda _c=False: self.front_requested.emit())
        self._apply_active()

    @staticmethod
    def _conn_combo(tip: str) -> QComboBox:
        c = _PopupCombo()
        # 本体は上限つきの可変幅（ヘッダ幅の暴発防止。想定外の長文は
        # ツールチップで読む）。r144: 狭い時は縮んでウィンドウを細くできる。
        # 展開リストは _PopupCombo が文字幅・項目数に合わせて広げる（r71）
        _elastic_width(c, 92, 196)
        c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(8)
        c.setMaxVisibleItems(12)
        c.setToolTip(tip)
        return c

    def set_app_icons(self, maya_exe=None, blender_exe=None):
        """インストール済み DCC の実行ファイルから正式アイコンを取り、バッジへ。
        見つからなければ文字バッジ（M / b）のまま。"""
        # r125: 右クリックメニューも同じアイコンを使うので、ここで共有しておく。
        set_dcc_exe_paths(maya_exe, blender_exe)
        for btn, exe, stem in ((self.maya_badge, maya_exe, "app_maya"),
                               (self.blender_badge, blender_exe, "app_blender")):
            ic = app_icon_for(exe)
            if ic.isNull():
                # r79: exe からアイコンが取れない場合（Store 版 Blender は ACL と
                # シェル拡張の問題で不可）は、ユーザーが用意した画像
                # resources/icons/app_<dcc>.png を使う（ユーザー提供のロゴ）。
                p = os.path.join(_ICON_DIR, stem + ".png")
                if os.path.isfile(p):
                    ic = QIcon(p)
            if not ic.isNull():
                btn.setIcon(ic)
                btn.setIconSize(QSize(dpx(18), dpx(18)))
                btn.setText("")

    def dcc(self) -> str:
        return self.switch.value()

    def set_dcc(self, v: str):
        self.switch.set_value(v, emit=False)
        self._apply_active()

    def _on_switch(self, v: str):
        self._apply_active()
        self.dcc_changed.emit(v)

    def set_launching(self, seconds):
        """起動ボタンを «起動中»（輪 + 経過の秒数）にする。None で戻す。大きさは変えない。"""
        b = self.launch_btn
        if seconds is None and self._launching is None:
            return
        first, self._launching = self._launching is None, seconds
        if seconds is None:
            b.setText("")
            b.setIcon(header_icon("launch"))
            b.setIconSize(QSize(dpx(18), dpx(18)))
            b.setStyleSheet("")
            self._apply_active()
            return
        if first:
            b.setIcon(_shape_icon("ring", "on_primary"))
            b.setIconSize(QSize(dpx(12), dpx(12)))
            b.setStyleSheet(dcss("QPushButton#mfmLaunchCta{padding:0px;}"))
        b.setText("%d" % seconds)
        b.setToolTip(tr("起動中 %d 秒\n窓が出たら、もう一度押せます", "Starting: %d s\nReady to press again once the window appears")
                     % seconds)

    def _apply_active(self):
        """選択中の側を強調（バッジの checked 状態＝QSS で明るく）。"""
        on_maya = self.switch.value() == "maya"
        for b, active in ((self.maya_badge, on_maya), (self.blender_badge, not on_maya)):
            b.setProperty("active", "1" if active else "0")
            b.style().unpolish(b)
            b.style().polish(b)
        self.launch_btn.setToolTip(
            tr("%s を起動（連携ポート付き）", "Launch %s (with bridge port)")
            % ("Maya" if on_maya else "Blender"))


class ActionBlock(QWidget):
    """右端: 1 段目にクリック動作 / D&D動作（アイコン＋コンボ）、2 段目にシーンクリーンアップのスイッチ。"""

    settings_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mfmActionBlock")
        self.setAttribute(Qt.WA_StyledBackground, True)
        g = QGridLayout(self)
        _two_rows(g)
        items = [tr("開く", "Open"), tr("インポート", "Import"),
                 tr("リファレンス", "Reference"), tr("何もしない (None)", "None")]
        self.click_icon = _icon_label("click", "🖱", tr("クリック動作（ファイルをクリックした時に DCC で行う操作）",
                                                     "Click action (what the DCC does when a file is clicked)"))
        self.click_combo = _PopupCombo()
        self.click_combo.addItems(items)
        self.click_combo.setToolTip(self.click_icon.toolTip())
        self.dnd_icon = _icon_label("dnd", "⇢", tr("D&D動作（ファイルを DCC のウィンドウへドロップした時の操作）",
                                                 "Drag & drop action (when files are dropped onto a DCC window)"))
        self.dnd_combo = _PopupCombo()
        self.dnd_combo.addItems(items)
        self.dnd_combo.setToolTip(self.dnd_icon.toolTip())
        for c in (self.click_combo, self.dnd_combo):
            # 広い時は「何もしない (None)」が見切れない 150px（r69）、
            # 狭い時は 96px まで詰まる（r144）
            _elastic_width(c, 96, 150)
        # ユーザー指示 2026-12-05: クリック動作と D&D 動作は最上部に 1 行で並べ、その下に
        # «シーンクリーンアップ» のスイッチ（既定 OFF）
        # 2026-12-16（ユーザー指示）: クリック動作の左隣にリファレンスプリセットの実行ボタン。
        # プルダウンは切り離せる（続けて別のプリセットを実行する時に毎回開かせない）。
        # 中身（一番上に歯車でエディタ・プリセットごとに «新規シーンに実行» «既存シーンに実行»）は
        # MainWindow が作る（_rebuild_preset_menu）。
        from core.compat import QMenu as _QMenu
        self.preset_btn = QToolButton()
        self.preset_btn.setObjectName("mfmPresetButton")
        self.preset_btn.setIcon(glyph_icon("🔗", 18))
        self.preset_btn.setIconSize(QSize(dpx(18), dpx(18)))
        self.preset_btn.setAutoRaise(True)
        keep_width(self.preset_btn, BTN)
        self.preset_btn.setFixedSize(dpx(BTN), dpx(BTN))
        self.preset_btn.setPopupMode(QToolButton.InstantPopup)
        self.preset_btn.setToolTip(tr("リファレンスプリセットを実行", "Run a reference preset"))
        self.preset_menu = _QMenu(self.preset_btn)
        self.preset_menu.setTitle(tr("リファレンスプリセット", "Reference presets"))
        self.preset_menu.setTearOffEnabled(True)
        self.preset_menu.setToolTipsVisible(True)
        self.preset_btn.setMenu(self.preset_menu)
        g.addWidget(self.preset_btn, 0, 0, Qt.AlignCenter)
        g.addWidget(self.click_icon, 0, 1, Qt.AlignCenter)
        g.addWidget(self.click_combo, 0, 2)
        g.addWidget(self.dnd_icon, 0, 3, Qt.AlignCenter)
        g.addWidget(self.dnd_combo, 0, 4)
        # 2 段目: ラベル → スイッチ（右端は歯車の右端に揃える。ユーザー指示 2026-12-05・2026-12-28）。文字はコンボと同じ大きさ・色
        from core.compat import QCheckBox as _QCB
        tip = tr("ON の時、Maya で開く・インポート・リファレンスする前にシーンを点検し、\n"
                 "無いプラグインやよく出る警告の元を一覧で出して直せるようにします",
                 "When on, scenes are checked before opening/importing/referencing in Maya,\n"
                 "and missing plug-ins and common warning sources are listed for fixing")
        row = QWidget()
        row.setObjectName("mfmCleanupRow")
        rl = self._row2 = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(dpx(6))
        rl.addStretch(1)
        self.cleanup_label = QLabel(tr("シーンクリーンアップ", "Scene cleanup"))
        self.cleanup_label.setObjectName("mfmCleanupLabel")
        self.cleanup_label.setToolTip(tip)
        self.cleanup_cb = _QCB()
        self.cleanup_cb.setObjectName("mfmCleanupSwitch")
        self.cleanup_cb.setToolTip(tip)
        self.cleanup_label.setBuddy(self.cleanup_cb)
        self.cleanup_label.mousePressEvent = lambda _e: self.cleanup_cb.toggle()
        rl.addWidget(self.cleanup_label)
        rl.addWidget(self.cleanup_cb)
        g.addWidget(row, 1, 0, 1, 6)
        # 設定の歯車は、どのツールでも右端に固定。1 段目に入れる（ユーザー指示 2026-12-28）
        from core.line_icons import icon_only
        self.settings_btn = QToolButton()
        self.settings_btn.setObjectName("mfmGear")
        icon_only(self.settings_btn, "gear", tr("設定", "Settings"), 22)
        self.settings_btn.setFixedSize(dpx(BTN), dpx(BTN))
        keep_width(self.settings_btn, BTN)
        self.settings_btn.setCursor(Qt.PointingHandCursor)
        self.settings_btn.clicked.connect(lambda _c=False: self.settings_requested.emit())
        g.addWidget(self.settings_btn, 0, 5, Qt.AlignCenter)

    def align_right(self):
        """スイッチの右端を、歯車の «見えている» 右端に合わせる（部品の枠ではなく絵の縁。ユーザー指示 2026-12-28）。

        歯車の絵はボタンより小さく、スイッチの右には文字のための空きがある。どちらも倍率で変わるので、その場で測る。"""
        gear, cb = self.settings_btn, self.cleanup_cb
        side = gear.iconSize().width()
        img = gear.icon().pixmap(gear.iconSize()).toImage()
        w, h = img.width(), img.height()
        right = next((x for x in range(w - 1, -1, -1)
                      if any(QColor(img.pixelColor(x, y)).alpha() > 60 for y in range(h))), w - 1)
        inset = (gear.width() - side) / 2.0 + (w - 1 - right) * side / float(max(1, w))
        cb.ensurePolished()
        op = QtWidgets.QStyleOptionButton()
        cb.initStyleOption(op)
        box = cb.style().subElementRect(QtWidgets.QStyle.SE_CheckBoxIndicator, op, cb)
        cb.setFixedWidth(box.right() + 1 + int(round(inset)))

    def place_update(self, btn):
        """Update ボタンを、2 段目のシーンクリーンアップの左に置く（出すかどうかは ui/update_ui.py）。

        2 段目は左が空いているので、出しても帯の幅は増えない（狭い窓でも重ならない）。
        右端はスイッチと歯車をそろえるので、その左に入れる。"""
        self.update_btn = btn
        self._row2.insertWidget(1, btn)


def _elastic_width(w, minimum: int, maximum: int):
    """幅を «詰められる» ようにする（r144）。

    固定幅だとヘッダ全体がそれ以上細くならず、ウィンドウ幅の下限になる
    （ユーザー指摘 2026-10-08「もう半分くらいは細くなっても大丈夫では」）。
    広い時は従来の幅、狭い時は minimum まで縮む。中身はツールチップで読める。"""
    w.setMinimumWidth(dpx(minimum))
    w.setMaximumWidth(dpx(maximum))
    try:
        w.setSizePolicy(QSizePolicy.Preferred, w.sizePolicy().verticalPolicy())
    except Exception:
        pass
    return w


def _icon_label(stem: str, fallback_text: str, tip: str, size: int = 20) -> QLabel:
    size = dpx(size)
    lab = QLabel()
    ic = header_icon(stem)
    if not ic.isNull():
        lab.setPixmap(ic.pixmap(size - dpx(4), size - dpx(4)))
    else:
        lab.setText(fallback_text)
    lab.setFixedSize(size, size)
    lab.setAlignment(Qt.AlignCenter)
    lab.setToolTip(tip)
    return lab
