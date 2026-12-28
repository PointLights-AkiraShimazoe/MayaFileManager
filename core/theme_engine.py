"""
Theme engine — design-token driven QSS generator.

ref → sys の2層トークンを config/design_tokens.json から読み込み、
QSS と QPalette に展開する（全ツール共通の見た目、2026-12-26）。

設計方針:
- 色・角丸・密度の値は **絶対にこのファイルへ直書きしない**（トークンJSONが単一の真実）
- ライト/ダーク切替は sys レイヤーの参照先差し替えのみで実現
- state layer (hover 8% / pressed 12%) を全ウィジェットに一貫適用

決まり（CLAUDE.md «デザイン方針» も参照）:
- 主操作・ON・選択だけが紫。意味を持つ信号色（エラー/同期状態）は例外
- 影は使わない。面の段差は明度だけで作る
- ボタン・入力・ナビはピル形状、カードは 12px
- font-weight は 500 まで（600/700 は使わない）
- 本文に純白は使わない（ダークは Ivory #ededf3）
- ライトでも面に純白は使わない（r146。paper_* の灰。眩しいと言われた）

ウィジェット個別の setStyleSheet からは qss_vars() を使う（色のベタ書き禁止）:
    from core.theme_engine import qss_vars
    self.setStyleSheet("QLabel{color:%(on_surface_dim)s;}" % qss_vars())

Usage:
    from core.theme_engine import apply_theme
    apply_theme(app, mode="dark")   # or "light"
"""

import json
import re
from pathlib import Path

from core.ui_scale import dcss, dpx

_TOKENS_FILE = Path(__file__).parent.parent / "config" / "design_tokens.json"
_REF_RE = re.compile(r"\{([a-z_.0-9]+)\}")

_cached_tokens = None
_current_mode = "dark"       # apply_theme が最後に適用したモード（qss_vars の既定）
# r120: qss_vars() の結果（モード別）。描画中に呼ばれるのでキャッシュする。
# 値は {mode: (tokens_obj, vars_dict)}。tokens_obj の同一性で作り直しを判定する。
_QSS_CACHE = {}


# ---------------------------------------------------------------------------
# Token loading / resolution
# ---------------------------------------------------------------------------

def load_tokens(force_reload=False):
    """design_tokens.json を読み込み、参照 ({ref.palette.xxx}) を解決して返す。"""
    global _cached_tokens
    if _cached_tokens is not None and not force_reload:
        return _cached_tokens

    with open(_TOKENS_FILE, encoding="utf-8") as f:
        raw = json.load(f)

    def lookup(path):
        node = raw
        for key in path.split("."):
            node = node[key]
        return node

    def resolve(value, depth=0):
        if depth > 8:
            raise ValueError(f"Token reference too deep: {value}")
        if isinstance(value, str):
            m = _REF_RE.fullmatch(value)
            if m:
                return resolve(lookup(m.group(1)), depth + 1)
            return value
        if isinstance(value, dict):
            return {k: resolve(v, depth) for k, v in value.items()}
        return value

    _cached_tokens = resolve(raw)
    return _cached_tokens


def system_mode() -> str:
    """OS の外観設定から "dark" / "light" を返す（r134）。

    Windows はレジストリの AppsUseLightTheme（1=ライト）が正解。
    それ以外の OS・読めない時は Qt のパレットの明るさで判定し、
    それも無理なら従来通り "dark"。"""
    import os as _os
    if _os.name == "nt":
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            try:
                val, _t = winreg.QueryValueEx(key, "AppsUseLightTheme")
            finally:
                winreg.CloseKey(key)
            return "light" if int(val) == 1 else "dark"
        except Exception:
            pass
    try:
        from core.compat import QApplication
        app = QApplication.instance()
        if app is not None:
            c = app.palette().color(app.palette().Window)
            # 知覚的な明度（単純な平均より見た目に近い）
            lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
            return "light" if lum >= 128 else "dark"
    except Exception:
        pass
    return "dark"


def resolve_mode(pref) -> str:
    """設定値（"system" / "dark" / "light"）を実際のモードへ解く（r134）。"""
    pref = str(pref or "dark")
    if pref == "system":
        return system_mode()
    return pref if pref in ("dark", "light") else "dark"


def get_colors(mode="dark"):
    """解決済みの sys カラーロール辞書を返す。"""
    tokens = load_tokens()
    return tokens["sys"][resolve_mode(mode)]


def current_mode() -> str:
    """apply_theme が最後に適用したモード（"dark" / "light"）。"""
    return _current_mode


def set_mode(mode: str) -> str:
    """QApplication には触れずにモードだけ切り替える。
    Maya 内起動では Maya 全体の見た目を壊さないよう apply_theme を呼ばないが、
    ウィジェット個別のスタイル（qss_vars）は設定に合わせる必要があるため使う。"""
    global _current_mode
    _current_mode = resolve_mode(mode)
    return _current_mode


def qss_vars(mode=None) -> dict:
    """ウィジェット個別の setStyleSheet 用に、色ロール＋形状・書体・密度を
    ひとまとめの dict で返す（"%(on_surface)s" 形式で差し込む）。
    アプリ全体の QSS と同じトークンを使うことで、ライト/ダークの取りこぼしを防ぐ。
    アンダースコア始まりの注釈キーは除外する。

    r120: **結果をモード別に覚える。** ここは «描画中に» 呼ばれる
    （ThumbnailDelegate.paint / StatusBadgeDelegate.paint はセル 1 つごとに
    呼ぶ）。中で矢印・チェックの PNG を作っているので 1 回 0.25ms ほど掛かり、
    セル数 × フレーム数だけ積み上がってカラムのスライドがカクついていた
    （ユーザー報告 2026-10-02）。トークンを読み直すかモードが変われば
    作り直す（load_tokens() は同じ dict を返すので «同一性» で判定できる）。
    """
    m = mode or _current_mode
    t = load_tokens()
    k = dpx(1000)                  # 矢印・チェックの絵は大きさごとに作る
    hit = _QSS_CACHE.get((m, k))
    if hit is not None and hit[0] is t:
        return dict(hit[1])        # 呼び出し側が書き換えても元を壊さない
    v = {k: val for k, val in t["sys"][m].items()
         if not k.startswith("_") and isinstance(val, str)}
    v.update({
        "r_s": t["shape"]["corner_small"],
        "r_m": t["shape"]["corner_medium"],
        "r_l": t["shape"]["corner_large"],
        "r_pill": t["shape"]["corner_pill"],
        "r_i": t["shape"]["corner_input"],
        "font": t["type"]["family"],
        "title_px": t["type"]["title_px"],
        "body_px": t["type"]["body_px"],
        "label_px": t["type"]["label_px"],
        "caption_px": t["type"]["caption_px"],
        "w_normal": t["type"]["weight_normal"],
        "w_strong": t["type"]["weight_strong"],
        "row_h": t["density"]["list_row_h"],
        "input_h": t["density"]["input_h"],
        "button_h": t["density"]["button_h"],
    })
    # r119: 自前で描く印（矢印・チェック）のパスもここから引けるようにする。
    # ウィジェット個別の setStyleSheet からも同じ画像を使えるようにするため。
    v.update({
        "arrow_png": _arrow_png(v["on_surface_variant"]),
        "arrow_png_dim": _arrow_png(v["on_surface_dim"]),
        "arrow_png_up": _arrow_png(v["on_surface_variant"], "up"),
        "arrow_png_up_dim": _arrow_png(v["on_surface_dim"], "up"),
        "check_png": _check_png(v["on_primary"]),
        "check_png_dim": _check_png(v["on_surface_dim"]),
        "dash_png": _check_png(v["on_primary"], "dash"),
    })
    # トグルスイッチ（QCheckBox）の絵: (名前, 地, 枠, つまみ, ON か)
    for name, bg, edge, knob, on in (
            ("sw_off", "field", "field_edge", "on_surface_variant", False),
            ("sw_off_h", "field_hover", "field_edge_hover", "on_surface", False),
            ("sw_off_d", "field_disabled", "hairline", "field_edge", False),
            ("sw_on", "primary", "primary_edge", "on_primary", True),
            ("sw_on_h", "primary_hover", "primary_edge", "on_primary", True),
            ("sw_on_d", "primary_disabled", "field_edge", "on_surface_dim", True)):
        v[name] = _switch_png(v[bg], v[edge], v[knob], on)
    _QSS_CACHE[(m, k)] = (t, v)
    return dict(v)


def _switch_png(bg: str, edge: str, knob: str, on: bool) -> str:
    """トグルスイッチの絵（42×22、2 倍の細かさで描く）を作ってパスを返す。"""
    from core.compat import QPixmap, QPainter, QColor, QPen, QtCore, Qt
    w, h = dpx(42), dpx(22)
    try:
        from core.settings_manager import SettingsManager
        base = SettingsManager._resolve_root()
    except Exception:
        base = Path.home() / ".maya_file_manager"
    key = "_".join(x.lstrip("#").lower() for x in (bg, edge, knob))
    out = Path(base) / "ui" / ("switch_%d_%s_%d.png" % (on, key, w))
    if out.exists():
        return out.as_posix()
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        for k, path in ((1, out), (2, out.with_name(out.stem + "@2x.png"))):
            pm = QPixmap(w * k, h * k)
            pm.fill(QColor(0, 0, 0, 0))
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            p.scale(k, k)
            p.setPen(QPen(QColor(edge), 1))
            p.setBrush(QColor(bg))
            r = QtCore.QRectF(0.5, 0.5, w - 1, h - 1)
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            d = h * 0.64
            m = (h - d) / 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(knob))
            p.drawEllipse(QtCore.QRectF(w - m - d if on else m, m, d, d))
            p.end()
            pm.save(str(path), "PNG")
    except Exception as _e:
        _swallow(_e, "core/theme_engine.py _switch_png")
        return ""
    return out.as_posix()


def area_accents(mode=None):
    """エリア（分割ペイン）ごとの識別色 [(面, 文字, 罫線), ...] をトークンから返す。"""
    t = load_tokens()
    m = mode or _current_mode
    return [tuple(x) for x in t["area_accents"][m]]


# ---------------------------------------------------------------------------
# コンボボックスの ▼（r86）
# ---------------------------------------------------------------------------

def _arrow_png(color: str, direction: str = "down") -> str:
    """三角（▼ / ▲）の PNG を作ってパスを返す（色・向きごとにキャッシュ）。

    QSS は subcontrol に文字を置けず、border で三角を作る CSS の小技も
    Qt では «小さな四角» にしか描かれない（実機確認）。確実に出すには
    画像を渡すしかないので、テーマ色に合わせた PNG をその場で生成する。

    r119: QSpinBox の上下ボタンにも使う。QSS で QSpinBox に背景と枠を
    当てると、スタイル既定の矢印が «地と同化して見えなくなる» ため
    （ユーザー報告 2026-10-01）。上向きもここで作る。"""
    try:
        from core.compat import QPixmap, QPainter, QColor, QPoint, Qt, QtGui
        QPolygon = QtGui.QPolygon
    except Exception:
        return ""
    key = color.lstrip("#").lower()
    try:
        from core.settings_manager import SettingsManager
        base = SettingsManager._resolve_root()
    except Exception:
        base = Path.home() / ".maya_file_manager"
    w, h = dpx(9), dpx(6)
    out = Path(base) / "ui" / ("arrow_%s_%s_%d.png" % (direction, key, w))
    if out.exists():
        return out.as_posix()
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        pm = QPixmap(w, h)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        if direction == "up":
            pts = [QPoint(0, h), QPoint(w, h), QPoint(w // 2, 0)]
        else:
            pts = [QPoint(0, 0), QPoint(w, 0), QPoint(w // 2, h)]
        p.drawPolygon(QPolygon(pts))
        p.end()
        pm.save(str(out), "PNG")
        return out.as_posix()
    except Exception:
        return ""


def _check_png(color: str, glyph: str = "check") -> str:
    """チェックマーク／横棒の PNG（色ごとにキャッシュ）。

    r119: QCheckBox に QSS で枠を当てるとスタイル既定のチェックが
    消えるため、印も自前で用意する。"""
    try:
        from core.compat import QPixmap, QPainter, QColor, Qt, QtGui
        QPen = QtGui.QPen
    except Exception:
        return ""
    key = color.lstrip("#").lower()
    try:
        from core.settings_manager import SettingsManager
        base = SettingsManager._resolve_root()
    except Exception:
        base = Path.home() / ".maya_file_manager"
    w = h = dpx(14)
    out = Path(base) / "ui" / ("mark_%s_%s_%d.png" % (glyph, key, w))
    if out.exists():
        return out.as_posix()
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        pm = QPixmap(w, h)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor(color))
        pen.setWidthF(w / 7.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        if glyph == "dash":
            p.drawLine(dpx(3), h // 2, w - dpx(3), h // 2)
        else:
            p.drawLine(dpx(3), dpx(7), dpx(6), dpx(10))
            p.drawLine(dpx(6), dpx(10), dpx(11), dpx(4))
        p.end()
        pm.save(str(out), "PNG")
        return out.as_posix()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# QSS generation
# ---------------------------------------------------------------------------

def build_qss(mode="dark"):
    """トークンからアプリ全体の QSS 文字列を生成する。"""
    mode = resolve_mode(mode)         # r134
    t = load_tokens()
    c = t["sys"][mode]
    den = t["density"]

    v = qss_vars(mode)
    v.update({
        # QSS の中で使う短い名前
        "surface_low": c["surface_container_low"],
        "surface_mid": c["surface_container"],
        "surface_high": c["surface_container_high"],
        "hover": c["state_hover"],
        "pressed": c["state_pressed"],
        "tree_row_h": den["tree_row_h"],
        "toolbar_h": den["toolbar_h"],
        # QSS の min-height は «枠と余白の内側» なので差し引く
        "input_in": den["input_h"] - 4,
        "button_in": den["button_h"] - 6,
    })

    qss = """
/* ===== generated by core/theme_engine.py — DO NOT EDIT COLORS HERE ===== */

QWidget {{
    background-color: {surface};
    color: {on_surface};
    font-family: {font};
    font-size: {body_px}px;
}}
QLabel {{ background: transparent; }}
QLabel:disabled {{ color: {on_surface_dim}; }}
QLabel#dim {{ color: {on_surface_dim}; font-size: {label_px}px; }}
QLabel#heading {{ color: {on_surface}; font-weight: {w_strong}; }}

QMainWindow, QDialog {{ background-color: {surface}; }}

/* ---------- Top app bar (toolbar) ---------- */
QToolBar {{
    background-color: {surface_low};
    border: none;
    min-height: {toolbar_h}px;
    spacing: 4px;
    padding: 2px 6px;
}}
QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {r_i}px;
    /* 24px 等の固定サイズ小ボタンの内容領域を潰さないよう控えめに */
    padding: 1px 3px;
    min-width: 0px;
    color: {on_surface_variant};
}}
QToolButton:hover {{ background-color: {fill_subtle_hover}; color: {on_surface}; }}
QToolButton:pressed {{ background-color: {fill_subtle_pressed}; }}
QToolButton:checked {{
    background-color: {primary_container};
    color: {on_primary_container};
    border-color: {primary_edge};
}}
QToolButton:disabled {{ color: {on_surface_dim}; }}
QToolButton::menu-indicator {{ image: none; }}

/* ---------- ボタン。紫は «いちばん大事な操作»（:default / #primary）だけ ---------- */
QPushButton {{
    background-color: {fill_subtle};
    color: {on_surface};
    border: 1px solid {field_edge};
    border-radius: {r_pill}px;
    min-height: {button_in}px;
    padding: 2px 14px;
    font-weight: {w_strong};
}}
QPushButton:hover {{ background-color: {fill_subtle_hover}; border-color: {field_edge_hover}; }}
QPushButton:pressed {{ background-color: {fill_subtle_pressed}; }}
QPushButton:checked {{ background-color: {primary}; color: {on_primary}; border-color: {primary_edge}; }}
QPushButton:default, QPushButton#primary {{
    background-color: {primary};
    color: {on_primary};
    border: 1px solid {primary_edge};
}}
QPushButton:default:hover, QPushButton#primary:hover, QPushButton:checked:hover {{ background-color: {primary_hover}; }}
QPushButton:default:pressed, QPushButton#primary:pressed {{ background-color: {primary_pressed}; }}
QPushButton:disabled, QPushButton:default:disabled, QPushButton#primary:disabled {{
    background-color: {field_disabled}; color: {on_surface_dim}; border-color: {hairline};
}}
QPushButton:checked:disabled {{ background-color: {primary_disabled}; }}
/* 2〜3 択は横並びの切り替え */
QFrame#tray {{ background-color: {card_top}; border: 1px solid {hairline}; border-radius: {r_pill}px; }}
QFrame#tray QPushButton {{ background-color: transparent; border-color: transparent; }}
QFrame#tray QPushButton:hover {{ background-color: {fill_subtle_hover}; }}
QFrame#tray QPushButton:checked {{ background-color: {primary}; border-color: {primary_edge}; }}

QWidget#mfmClear {{ background: transparent; }}

/* ---------- 入力欄 ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background-color: {field};
    color: {on_surface};
    border: 1px solid {field_edge};
    border-radius: {r_i}px;
    min-height: {input_in}px;
    padding: 1px 8px;
    selection-background-color: {selection};
    selection-color: {on_selection};
}}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover, QTextEdit:hover, QPlainTextEdit:hover {{
    background-color: {field_hover}; border-color: {field_edge_hover};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1px solid {primary_edge};
}}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled, QTextEdit:disabled, QPlainTextEdit:disabled {{
    background-color: {field_disabled}; color: {on_surface_dim}; border-color: {hairline};
}}
/* プルダウンであることが一目で分かるように ▼ を必ず描く（r86、ユーザー指示）。
   Qt の QSS は subcontrol に文字を置けないため、border で三角形を作る。
   image:none を付けないとスタイル既定の矢印と二重になる環境がある。 */
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    border: none;
    width: 18px;
}}
QComboBox::down-arrow {{
    image: url("{arrow_png}");
    width: 9px;
    height: 6px;
    margin-right: 6px;
}}
QComboBox::down-arrow:disabled {{ image: url("{arrow_png_dim}"); }}
QComboBox::down-arrow:on {{ margin-top: 1px; }}
QComboBox QAbstractItemView {{
    background-color: {card_top};
    color: {on_surface};
    border: 1px solid {field_edge};
    border-radius: {r_s}px;
    padding: 3px;
    outline: none;
    selection-background-color: {selection};
    selection-color: {on_selection};
}}
/* 展開リストの1行: ヘッダの透明コンボでも潰れない高さと余白（r71） */
QComboBox QAbstractItemView::item {{
    min-height: 22px;
    padding: 2px 8px;
    color: {on_surface};
}}
QComboBox QAbstractItemView::item:hover {{ background-color: {hover}; }}
QComboBox QAbstractItemView::item:selected {{
    background-color: {selection};
    color: {on_selection};
}}

/* ---------- Item views (browser / tree / list) ---------- */
QTreeView, QListView, QColumnView, QTableView, QListWidget, QTreeWidget, QTableWidget {{
    background-color: {surface_low};
    alternate-background-color: {card_top};
    gridline-color: {hairline};
    border: 1px solid {hairline};
    border-radius: {r_i}px;
    outline: 0;
}}
QTreeView::item {{ min-height: {tree_row_h}px; border-radius: {r_s}px; }}
QListView::item, QTableView::item {{ min-height: {row_h}px; border-radius: {r_s}px; }}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover,
QListWidget::item:hover, QTreeWidget::item:hover {{
    background-color: {hover};
}}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected,
QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {selection};
    color: {on_selection};
}}
/* r144: «下階層を表示中» の印（親カラムの選択＝フォーカスの無い列）。
   ユーザー指摘 2026-10-08「ハイライト表示があまりにも見えづらい」。
   操作中の選択より一段弱く、でも面からははっきり浮く明度にする。 */
QTreeView::item:selected:!active, QListView::item:selected:!active,
QTableView::item:selected:!active, QListWidget::item:selected:!active,
QTreeWidget::item:selected:!active {{
    background-color: {selection_open};
    color: {on_selection_open};
}}
QHeaderView::section {{
    background-color: {card_top};
    color: {on_surface_dim};
    border: none;
    border-bottom: 1px solid {hairline};
    padding: 4px 8px;
    font-size: {label_px}px;
    font-weight: {w_strong};
}}

/* ---------- Docks / panels ---------- */
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{
    background-color: {surface_low};
    color: {on_surface_variant};
    padding: 5px 10px;
    font-size: {label_px}px;
    font-weight: {w_strong};
}}
QSplitter::handle {{ background-color: {hairline}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
/* アドレス欄の «ディレクトリ｜ファイル名» のバー（r146）。
   掴めないと意味が無いので当たり判定は 7px 取るが、**線は出さない**。
   線を引くと、丸い角を持つ入力欄との間でどうしても «ズレて見える»
   （ユーザー報告 2026-10-15）。欄と欄の間の «すき間» そのものが仕切りに
   なっているので、普段は透明にしておき、乗せた時だけ中央に出す。 */
QSplitter#mfmAddressSplit::handle:horizontal {{
    width: 7px;
    background-color: transparent;
    border: none;
    image: none;
}}
QSplitter#mfmAddressSplit::handle:horizontal:hover {{
    background-color: {primary};
    margin: 5px 3px;
    border-radius: 1px;
}}

/* ---------- Tabs ---------- */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid {hairline};
}}
QTabBar::tab {{
    background: transparent;
    color: {on_surface_dim};
    padding: 6px 14px;
    border: none;
    border-bottom: 2px solid transparent;
    font-weight: {w_strong};
}}
QTabBar::tab:hover {{ color: {on_surface}; }}
QTabBar::tab:selected {{
    color: {on_surface};
    border-bottom: 2px solid {primary_edge};
}}

/* ---------- Menus ---------- */
QMenuBar {{ background-color: {surface_low}; }}
QMenuBar::item {{ padding: 4px 6px; border-radius: {r_s}px; }}
QMenuBar::item:selected {{ background-color: {hover}; }}
QMenu {{ icon-size: 16px;
    background-color: {card_top};
    border: 1px solid {field_edge};
    border-radius: {r_i}px;
    padding: 6px;
}}
QMenu::item {{ padding: 5px 24px 5px 12px; border-radius: {r_s}px; }}
QMenu::item:selected {{ background-color: {fill_subtle_hover}; color: {on_surface}; }}
QMenu::item:disabled {{ color: {on_surface_dim}; background-color: transparent; }}
QMenu::separator {{ height: 1px; background: {hairline}; margin: 4px 8px; }}

/* ---------- Scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle {{
    background: {fill_subtle_pressed};
    border-radius: 5px;
    min-height: 28px;
    min-width: 28px;
}}
QScrollBar::handle:hover {{ background: {field_edge_hover}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
/* 縦横のバーが両方出た時の角。何も書かないと黒い枠の四角が残る（2026-12-26） */
QAbstractScrollArea::corner {{ background: transparent; border: none; }}

/* ---------- Status bar / tooltips ---------- */
QStatusBar {{
    background-color: {surface_low};
    color: {on_surface_variant};
    font-size: {label_px}px;
}}
QToolTip {{
    background-color: {card_top};
    color: {on_surface};
    border: 1px solid {field_edge};
    padding: 5px 9px;
}}

/* ---------- Misc ---------- */
QGroupBox {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {card_top}, stop:1 {card_bottom});
    border: 1px solid {hairline};
    border-radius: {r_m}px;
    margin-top: 10px;
    padding: 12px 10px 8px 10px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: {on_surface_dim};
    background-color: {surface};
    font-size: {label_px}px;
}}
QScrollArea {{ border: none; background: transparent; }}
QSlider::groove:horizontal {{ height: 4px; background: {field_edge}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {primary}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -6px 0; border-radius: 7px;
    background: {on_surface}; border: 2px solid {primary};
}}
QProgressBar {{
    background-color: {surface_low};
    border: none;
    border-radius: {r_s}px;
    text-align: center;
    min-height: 6px;
}}
QProgressBar::chunk {{ background-color: {primary}; border-radius: {r_s}px; }}
/* ---------- QSpinBox の上下ボタン（r119）----------
   QSS で QSpinBox に背景・枠を当てると、スタイル既定の小さな矢印が
   地と同化して «見えない» 状態になる（ユーザー報告 2026-10-01）。
   コンボの ▼ と同じ方式で、テーマ色の PNG を明示的に置く。 */
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    background-color: transparent;
    border: none;
    width: 18px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-position: top right;
    margin: 2px 2px 0 0;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-position: bottom right;
    margin: 0 2px 2px 0;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {fill_subtle_pressed};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{arrow_png_up}"); width: 9px; height: 6px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{arrow_png}"); width: 9px; height: 6px;
}}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::up-arrow:off, QDoubleSpinBox::up-arrow:off {{
    image: url("{arrow_png_up_dim}");
}}
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled,
QSpinBox::down-arrow:off, QDoubleSpinBox::down-arrow:off {{
    image: url("{arrow_png_dim}");
}}

/* ---------- ON / OFF はトグルスイッチ。一覧の行の中だけ小さな四角 ---------- */
QCheckBox {{ color: {on_surface}; background: transparent; spacing: 8px; }}
QCheckBox:disabled {{ color: {on_surface_dim}; }}
QCheckBox::indicator {{ width: 42px; height: 22px; image: url("{sw_off}"); }}
QCheckBox::indicator:hover {{ image: url("{sw_off_h}"); }}
QCheckBox::indicator:checked {{ image: url("{sw_on}"); }}
QCheckBox::indicator:checked:hover {{ image: url("{sw_on_h}"); }}
QCheckBox::indicator:disabled {{ image: url("{sw_off_d}"); }}
QCheckBox::indicator:checked:disabled {{ image: url("{sw_on_d}"); }}
QTreeView::indicator, QListView::indicator, QTableView::indicator,
QMenu::indicator, QCheckBox#rowCheck::indicator, QRadioButton::indicator {{
    width: 14px; height: 14px;
    border: 1px solid {on_surface_variant};
    border-radius: 4px;
    background-color: {field};
    image: none;
}}
QMenu::indicator {{ left: 6px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QTreeView::indicator:hover, QListView::indicator:hover, QTableView::indicator:hover,
QCheckBox#rowCheck::indicator:hover, QRadioButton::indicator:hover {{ border-color: {primary_edge}; }}
QTreeView::indicator:checked, QListView::indicator:checked, QTableView::indicator:checked,
QMenu::indicator:checked, QCheckBox#rowCheck::indicator:checked {{
    background-color: {primary};
    border-color: {primary_edge};
    image: url("{check_png}");
}}
QTreeView::indicator:indeterminate, QListView::indicator:indeterminate,
QCheckBox#rowCheck::indicator:indeterminate {{
    background-color: {primary};
    border-color: {primary_edge};
    image: url("{dash_png}");
}}
QCheckBox#rowCheck::indicator:disabled {{ border-color: {hairline}; background-color: {field_disabled}; }}
QCheckBox#rowCheck::indicator:checked:disabled {{ image: url("{check_png_dim}"); }}
QRadioButton::indicator:checked {{ background-color: {primary}; border: 4px solid {field}; }}

/* =====================================================================
   視認性の階層（r56）。objectName で面を分ける:
     1) mfmBrowserPanel  … ブラウジング（主役）: 一段明るい面＋強いヘアライン枠
     2) mfmSidePanel     … ブックマーク/履歴（脇役）: 地の色・枠なし・控えめな文字
        mfmPresetBar     … プリセット行（脇役）: 同上
     3) mfmHeaderCorner / QMenuBar … ヘッダ（背景）: 最も沈めた面・薄い文字
   ===================================================================== */

/* 1) ブラウジング面 */
QWidget#mfmBrowserPanel {{
    background-color: {plane_focus};
    border: 1px solid {plane_focus_border};
    border-radius: {r_m}px;
}}
#mfmBrowserPanel QListView, #mfmBrowserPanel QColumnView,
#mfmBrowserPanel QTreeView, #mfmBrowserPanel QListWidget {{
    background-color: {plane_focus};
    color: {on_surface};
}}
QFrame#mfmBrowserToolbar {{ background-color: {plane_focus}; border: none; }}
#mfmBrowserPanel QLabel {{ background-color: transparent; }}

/* インライン名前変更のエディタ（項目の上に重ねるため «不透明» が必須。
   フロストウォッシュ（半透明）だと下の項目名が透けて二重に見える） */
QLineEdit#mfmInlineRename {{
    background-color: {surface_high};
    color: {on_surface};
    border: 1px solid {primary_edge};
    border-radius: 4px;
    padding: 0px 4px;
    min-height: 0px;
    selection-background-color: {selection};
    selection-color: {on_selection};
}}

/* 2) サイドバー（ブックマーク/履歴）・プリセット行 */
QWidget#mfmSidePanel, QWidget#mfmPresetBar {{ background-color: {plane_side}; }}
#mfmSidePanel QTreeWidget, #mfmSidePanel QListWidget, #mfmSidePanel QTreeView {{
    background-color: transparent;
    border: none;
    color: {on_surface_variant};
    font-size: {label_px}px;
}}
#mfmSidePanel QLabel {{ color: {on_surface_dim}; font-size: {label_px}px; }}
#mfmSidePanel QToolButton {{ color: {on_surface_dim}; font-size: {label_px}px; }}
#mfmSidePanel QLineEdit {{ font-size: {label_px}px; min-height: 22px; }}

/* 3) ヘッダ（メニューバー＋右肩ウィジェット） */
QMenuBar {{
    background-color: {plane_header};
    color: {on_surface_variant};
    border: none;
}}
QMenuBar::item {{ color: {on_surface_variant}; }}
QMenuBar::item:selected {{ background-color: {hover}; color: {on_surface}; }}
QWidget#mfmHeaderCorner {{ background-color: {plane_header}; }}
/* ヘッダ中央の DCC ブロック／右端の動作ブロック（r67）: ヘッダと同じ面 */
QWidget#mfmDccBlock, QWidget#mfmActionBlock {{ background-color: {plane_header}; }}
#mfmDccBlock QComboBox, #mfmActionBlock QComboBox {{
    background-color: transparent;
    color: {on_surface_variant};
    border: 1px solid {hairline};
    font-size: {label_px}px;
    min-height: 23px;
    padding: 0px 6px;
}}
#mfmDccBlock QComboBox:hover, #mfmActionBlock QComboBox:hover {{ background-color: {fill_subtle}; }}
#mfmActionBlock QWidget#mfmCleanupRow {{ background-color: transparent; }}
#mfmActionBlock QLabel#mfmCleanupLabel {{
    color: {on_surface_variant}; font-size: {label_px}px; border: none; padding: 0px;
}}
#mfmDccBlock QToolButton, #mfmActionBlock QLabel {{
    color: {on_surface_dim};
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 11px;
}}
#mfmDccBlock QToolButton:hover {{ background-color: {fill_subtle_hover}; }}
/* M / b バッジ: 選択中は明るく（violet ティント＋枠）、非選択は沈める */
QToolButton#mfmDccBadge {{ font-weight: {w_strong}; color: {on_surface_dim}; }}
QToolButton#mfmDccBadge[active="1"] {{
    color: {on_primary_container};
    background-color: {cta_tint};
    border: 1px solid {primary_edge};
}}
#mfmHeaderCorner QLabel {{ color: {on_surface_dim}; font-size: {label_px}px; }}
#mfmHeaderCorner QComboBox {{
    background-color: transparent;
    color: {on_surface_variant};
    border: 1px solid {hairline};
    font-size: {label_px}px;
    min-height: 23px;
    padding: 0px 6px;
}}
#mfmHeaderCorner QComboBox:hover {{ background-color: {fill_subtle}; }}
#mfmHeaderCorner QToolButton {{ color: {on_surface_dim}; }}
/* 起動: ヘッダでいちばん大事な操作 */
QPushButton#mfmLaunchCta {{
    background-color: {primary};
    color: {on_primary};
    border: 1px solid {primary_edge};
    border-radius: {r_pill}px;
    font-weight: {w_strong};
    padding: 1px 14px;
    min-height: 24px;
}}
QPushButton#mfmLaunchCta:hover {{ background-color: {primary_hover}; }}
QPushButton#mfmLaunchCta:pressed {{ background-color: {primary_pressed}; }}
/* 2026-12-12: 新しい版がある時だけシーンクリーンアップの左に出る Update ボタン（注意・更新の色の線と文字） */
#mfmHeaderCorner QToolButton#mfmUpdateBtn {{
    background-color: transparent;
    color: {status_busy};
    border: 1px solid {status_busy};
    border-radius: 9px;
    font-weight: {w_strong};
    padding: 0px 10px;
    min-height: 20px;
}}
#mfmHeaderCorner QToolButton#mfmUpdateBtn:hover {{ background-color: {fill_subtle}; }}
""".format(**v)
    return dcss(qss)


# ---------------------------------------------------------------------------
# Application entry
# ---------------------------------------------------------------------------

def apply_to_window(win, mode=None):
    """Maya の中では、アプリ全体ではなく MFM の窓にだけ見た目を当てる（子の窓へも伝わる）。"""
    mode = resolve_mode(mode or _current_mode)
    win.setPalette(make_palette(mode))
    win.setStyleSheet(build_qss(mode))


def make_palette(mode):
    """トークンから QPalette を作る。"""
    from core.compat import QPalette, QColor
    c = get_colors(mode)

    def qc(value):
        # rgba() 文字列は QPalette には使わないため hex のみ対応
        return QColor(value)

    palette = QPalette()
    palette.setColor(QPalette.Window,          qc(c["surface"]))
    palette.setColor(QPalette.WindowText,      qc(c["on_surface"]))
    palette.setColor(QPalette.Base,            qc(c["surface_container_low"]))
    palette.setColor(QPalette.AlternateBase,   qc(c["surface_container"]))
    palette.setColor(QPalette.ToolTipBase,     qc(c["surface_container_high"]))
    palette.setColor(QPalette.ToolTipText,     qc(c["on_surface"]))
    palette.setColor(QPalette.Text,            qc(c["on_surface"]))
    palette.setColor(QPalette.Button,          qc(c["surface_container_high"]))
    palette.setColor(QPalette.ButtonText,      qc(c["on_surface"]))
    palette.setColor(QPalette.BrightText,      qc(c["error"]))
    palette.setColor(QPalette.Link,            qc(c["primary"]))
    palette.setColor(QPalette.Highlight,       qc(c["selection"]))
    palette.setColor(QPalette.HighlightedText, qc(c["on_selection"]))
    return palette


def apply_theme(app, mode="dark"):
    """
    QApplication にテーマを適用する。
    Fusion スタイル + トークン由来 QPalette + 生成 QSS の3点セット。
    実行時の再呼び出し（テーマ切替）にも対応。
    """
    global _current_mode
    mode = resolve_mode(mode)         # r134: "system" をここで解く
    _current_mode = mode
    app.setStyle("Fusion")
    app.setPalette(make_palette(mode))
    app.setStyleSheet(build_qss(mode))


def switch_colors(mode=None):
    """DccSwitch（ヘッダの Maya⇔Blender 切替）の色をトークンから返す。
    r88: ON/OFF に見えないよう «左右で同じ» 配色にする。
    トラック=surface_container_high（左右共通）/ ノブ=primary（左右共通）/
    枠=hairline_strong / 反対側の止まり位置の点=on_surface_dim。"""
    c = get_colors(mode or _current_mode)
    return {"track": c["surface_container_high"], "knob": c["primary"],
            "border": c["outline"], "tick": c["on_surface_dim"]}


def export_qss(mode="dark", out_path=None):
    """生成QSSをファイルへ書き出す（デバッグ・外部利用向け）。"""
    qss = build_qss(mode)
    if out_path:
        Path(out_path).write_text(qss, encoding="utf-8")
    return qss
