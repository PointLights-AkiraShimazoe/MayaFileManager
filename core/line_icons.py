# -*- coding: utf-8 -*-
"""線で描くアイコン（全ツール共通の UI の決まり: 24 の升目・線 1.8・丸い端）。

絵文字や記号の文字は環境で形・大きさ・色が変わるので、画面のアイコンは全部ここで描く。
形は {名前: [部品, ...]}。部品は ("l", x, y, x, y, ...) 折れ線 / ("z", ...) 閉じた線 /
("c", cx, cy, r) 円 / ("r", x, y, w, h, 角丸) 四角 / ("a", x, y, w, h, 開始角, 角度) 弧。
種類の末尾に "f" を付けると塗りつぶす。
"""
import math
from core.own_theme import current_mode, qss_vars
from core.ui_scale import dpx

_FOLDER = ("z", 3, 6, 9, 6, 11, 8.5, 21, 8.5, 21, 19, 3, 19)
_FILE = [("z", 6, 3, 14, 3, 19, 8, 19, 21, 6, 21), ("l", 14, 3, 14, 8, 19, 8)]


def _gear():
    out = [("c", 12, 12, 3.2), ("c", 12, 12, 6.6)]
    for i in range(8):
        a = math.pi * i / 4
        out.append(("l", 12 + 6.6 * math.cos(a), 12 + 6.6 * math.sin(a),
                    12 + 9.4 * math.cos(a), 12 + 9.4 * math.sin(a)))
    return out


def _star():
    p = []
    for i in range(10):
        r = 9.2 if i % 2 == 0 else 4.0
        a = -math.pi / 2 + math.pi * i / 5
        p += [12 + r * math.cos(a), 12.6 + r * math.sin(a)]
    return [("z",) + tuple(p)]


SHAPES = {
    "folder": [_FOLDER],
    "folder_open": [("l", 3, 18, 3, 6, 9, 6, 11, 8.5, 19, 8.5, 19, 11),
                    ("z", 6, 11, 22, 11, 19, 19, 3, 19)],
    "folder_plus": [_FOLDER, ("l", 12, 11, 12, 16.6), ("l", 9.2, 13.8, 14.8, 13.8)],
    "file": _FILE,
    "file_plus": _FILE + [("l", 12.5, 11, 12.5, 17), ("l", 9.5, 14, 15.5, 14)],
    "clipboard": [("r", 5, 5, 14, 16, 2), ("r", 9, 3, 6, 4, 1)],
    "copy": [("r", 8, 8, 12, 12, 2), ("l", 4, 15.5, 4, 5.5, 5.5, 4, 15.5, 4)],
    "tag": [("z", 4, 4, 12, 4, 21, 13, 13, 21, 4, 12), ("c", 8.2, 8.2, 1.2)],
    "star": _star(),
    "scissors": [("c", 6.5, 6.5, 2.5), ("c", 6.5, 17.5, 2.5), ("l", 8.6, 8, 20, 17.5), ("l", 8.6, 16, 20, 6.5)],
    "pencil": [("z", 4, 20, 5, 15.5, 16, 4.5, 19.5, 8, 8.5, 19), ("l", 13.6, 7, 17, 10.4)],
    "pencils": [("z", 3, 17, 4, 13, 13, 4, 16, 7, 7, 16), ("l", 10, 20.5, 20.5, 10)],
    "trash": [("l", 4, 7, 20, 7), ("l", 9, 7, 9, 4, 15, 4, 15, 7), ("l", 6, 7, 7, 20, 17, 20, 18, 7),
              ("l", 10, 11, 10, 16), ("l", 14, 11, 14, 16)],
    "list": [("l", 8, 6, 20, 6), ("l", 8, 12, 20, 12), ("l", 8, 18, 20, 18),
             ("cf", 4.2, 6, 0.9), ("cf", 4.2, 12, 0.9), ("cf", 4.2, 18, 0.9)],
    "grid": [("r", 4, 4, 6.5, 6.5, 1.2), ("r", 13.5, 4, 6.5, 6.5, 1.2),
             ("r", 4, 13.5, 6.5, 6.5, 1.2), ("r", 13.5, 13.5, 6.5, 6.5, 1.2)],
    "monitor": [("r", 3, 4, 18, 12.5, 2), ("l", 12, 16.5, 12, 20), ("l", 8, 20, 16, 20)],
    "refresh": [("a", 4.5, 4.5, 15, 15, 60, 240), ("l", 19.5, 4.5, 19.5, 9, 15, 9)],
    "gear": _gear(),
    "info": [("c", 12, 12, 9), ("l", 12, 11, 12, 16.5), ("cf", 12, 7.6, 1.1)],
    "right": [("l", 4, 12, 20, 12), ("l", 14, 6, 20, 12, 14, 18)],
    "sliders": [("l", 4, 7, 20, 7), ("l", 4, 17, 20, 17), ("cf", 9, 7, 2.2), ("cf", 15, 17, 2.2)],
    "link": [("a", 3, 8, 8, 8, 60, 240), ("a", 13, 8, 8, 8, -120, 240), ("l", 8.5, 12, 15.5, 12)],
    "close": [("l", 6, 6, 18, 18), ("l", 18, 6, 6, 18)],
    "up": [("l", 6, 15, 12, 9, 18, 15)],
    "down": [("l", 6, 9, 12, 15, 18, 9)],
    "chevron_right": [("l", 9, 6, 15, 12, 9, 18)],
    "left": [("l", 20, 12, 4, 12), ("l", 10, 6, 4, 12, 10, 18)],
    "undo": [("l", 8, 4, 4, 8, 8, 12), ("l", 4, 8, 15, 8), ("a", 10, 8, 10, 10, 90, -180), ("l", 15, 18, 8, 18)],
    "redo": [("l", 16, 4, 20, 8, 16, 12), ("l", 20, 8, 9, 8), ("a", 4, 8, 10, 10, 90, 180), ("l", 9, 18, 16, 18)],
    "search": [("c", 10.5, 10.5, 6), ("l", 15, 15, 20.5, 20.5)],
    "sort": [("l", 8, 4, 8, 20), ("l", 4.5, 7.5, 8, 4, 11.5, 7.5), ("l", 16, 4, 16, 20), ("l", 12.5, 16.5, 16, 20, 19.5, 16.5)],
    "check": [("l", 5, 12.5, 10, 17.5, 19.5, 7)],
    "play": [("z", 7.5, 5, 18.5, 12, 7.5, 19)],
    "save": [("z", 4, 4, 16.5, 4, 20, 7.5, 20, 20, 4, 20), ("l", 8, 4, 8, 9, 15, 9, 15, 4), ("r", 7.5, 13, 9, 7, 0.5)],
    "plus": [("l", 12, 5, 12, 19), ("l", 5, 12, 19, 12)],
    "download": [("l", 12, 3.5, 12, 15), ("l", 7, 10.2, 12, 15, 17, 10.2), ("l", 4, 16, 4, 20, 20, 20, 20, 16)],
    "clock": [("c", 12, 12, 8.6), ("l", 12, 7, 12, 12, 15.6, 14)],
    "palette": [("c", 12, 12, 8.8), ("cf", 8.4, 9.4, 1.2), ("cf", 12.6, 7.4, 1.2), ("cf", 16, 10.6, 1.2)],
    "pin": [("l", 8, 3.5, 16, 3.5), ("l", 9.5, 3.5, 9.5, 10, 6.5, 14, 17.5, 14, 14.5, 10, 14.5, 3.5), ("l", 12, 14, 12, 21)],
    "compact": [("r", 3, 4, 18, 16, 2), ("rf", 12.5, 12, 6, 5.5, 1)],
    "expand": [("r", 3, 14, 7, 7, 1.4), ("l", 13, 11, 20, 4), ("l", 14, 4, 20, 4, 20, 10)],
    "dir:dr": [("cf", 5, 5, 2.4), ("r", 9, 9, 12, 12, 2)],
    "dir:dl": [("cf", 19, 5, 2.4), ("r", 3, 9, 12, 12, 2)],
    "dir:ul": [("cf", 19, 19, 2.4), ("r", 3, 3, 12, 12, 2)],
    "dir:ur": [("cf", 5, 19, 2.4), ("r", 9, 3, 12, 12, 2)],
    "note": [("r", 4, 4, 16, 16, 2), ("l", 8, 9, 16, 9), ("l", 8, 13, 16, 13), ("l", 8, 17, 12.5, 17)],
    "front": [("r", 3, 3, 12, 12, 2), ("rf", 9.5, 9.5, 11.5, 11.5, 2)],
    "click": [("z", 6, 3.5, 18.5, 12.5, 12.8, 13.6, 9.8, 19.5)],
    "dnd": [("r", 12, 5, 9, 14, 2), ("l", 2.5, 12, 13.5, 12), ("l", 9.5, 8, 13.5, 12, 9.5, 16)],
    "package": [("z", 12, 3, 20.5, 7.5, 20.5, 16.5, 12, 21, 3.5, 16.5, 3.5, 7.5),
                ("l", 3.5, 7.5, 12, 12, 20.5, 7.5), ("l", 12, 12, 12, 21)],
    "film": [("r", 3, 5, 18, 14, 2), ("l", 8, 5, 8, 19), ("l", 16, 5, 16, 19), ("l", 3, 12, 8, 12), ("l", 16, 12, 21, 12)],
    "warning": [("z", 12, 4, 21, 20, 3, 20), ("l", 12, 10, 12, 14.5), ("cf", 12, 17.2, 1.0)],
    "merge": [("l", 5, 4, 5, 8, 12, 13, 12, 20), ("l", 19, 4, 19, 8, 12, 13)],
    "script": [("l", 8, 7, 3, 12, 8, 17), ("l", 16, 7, 21, 12, 16, 17), ("l", 13.5, 5, 10.5, 19)],
    "tabs": [("r", 9, 4, 12, 16, 2), ("l", 5, 5, 5, 7), ("l", 5, 11, 5, 13), ("l", 5, 17, 5, 19)],
    "split": [("r", 3, 4, 18, 16, 2), ("l", 3, 12, 21, 12)],
    "box_all": [("r", 4, 4, 16, 16, 3), ("l", 8, 12.4, 11, 15.4, 16.2, 9)],
    "box_none": [("r", 4, 4, 16, 16, 3)],
    "box_toggle": [("r", 4, 4, 16, 16, 3), ("zf", 6.5, 17.5, 17.5, 6.5, 17.5, 17.5)],
    "cloud": [("a", 3, 9.5, 8, 8.5, 60, 210), ("a", 7, 5, 9.5, 9.5, 20, 150), ("a", 13, 9.5, 8, 8.5, -90, 190), ("l", 7, 18, 17, 18)],
    "branch": [("c", 6.5, 5.5, 2.2), ("c", 6.5, 18.5, 2.2), ("c", 17.5, 8, 2.2), ("l", 6.5, 7.7, 6.5, 16.3),
               ("l", 17.5, 10.2, 17.5, 12, 6.5, 14.5)],
    "levels": [("l", 6, 5, 12, 10.5, 18, 5), ("l", 6, 13, 12, 18.5, 18, 13)],
    "level": [("l", 12, 4, 12, 18), ("l", 6.5, 12.6, 12, 18, 17.5, 12.6)],
    "help": [("c", 12, 12, 9), ("a", 9, 6.6, 6, 6, 180, -230), ("l", 12, 12.6, 12, 14), ("cf", 12, 17, 1.0)],
}

# 絵文字・記号で書いてあった所を線の絵へ読み替える
GLYPHS = {
    "📁": "folder", "🗂": "folder_open", "📄": "file", "📋": "clipboard", "🏷": "tag", "⭐": "star", "★": "star",
    "✂": "scissors", "⧉": "copy", "✏": "pencil", "✏✏": "pencils", "🗑": "trash", "▤": "list", "☰": "list",
    "🖥": "monitor", "🔄": "refresh", "⟳": "refresh", "⚙": "gear", "ℹ": "info", "➡": "right", "🧩": "sliders",
    "🔗": "link", "✕": "close", "▲": "up", "▼": "down", "←": "left", "↶": "undo", "↷": "redo", "▦": "grid",
    "🔍": "search", "↕": "sort", "✓": "check", "▶": "play", "💾": "save", "✚": "plus", "⇩": "download",
    "🕐": "clock", "🎨": "palette", "🎬": "film", "📦": "package", "⚠": "warning", "⛓": "merge", "📜": "script",
    "⎇": "branch", "☁": "cloud", "⇊": "levels", "⇣": "level", chr(0xFF0B): "plus", "+": "plus", "…": "folder_open", "⊞": "grid", "🗒": "note",
    "🗖": "front", "🖱": "click", "⇢": "dnd", "📁+": "folder_plus", "📄+": "file_plus",
}

_cache = {}


def _paint(p, name, k, color, width):
    from core.compat import Qt, QColor, QPen, QtCore, QtGui
    P = QtCore.QPointF
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    for part in SHAPES[name]:
        kind, v = part[0], part[1:]
        p.setBrush(QColor(color) if kind.endswith("f") else Qt.NoBrush)
        kind = kind[0]
        if kind in "lz":
            poly = QtGui.QPolygonF([P(v[i] * k, v[i + 1] * k) for i in range(0, len(v), 2)])
            (p.drawPolygon if kind == "z" else p.drawPolyline)(poly)
        elif kind == "c":
            p.drawEllipse(P(v[0] * k, v[1] * k), v[2] * k, v[2] * k)
        elif kind == "r":
            p.drawRoundedRect(QtCore.QRectF(v[0] * k, v[1] * k, v[2] * k, v[3] * k), v[4] * k, v[4] * k)
        elif kind == "a":
            p.drawArc(QtCore.QRectF(v[0] * k, v[1] * k, v[2] * k, v[3] * k), int(v[4] * 16), int(v[5] * 16))


def pixmap(name: str, size: int, color: str, ratio: float = 1.0):
    """size は画面の px（倍率を掛けた後）。小さい時も線が消えないよう 1.2px は残す。"""
    from core.compat import QPixmap, QPainter, Qt
    n = max(1, int(round(size * ratio)))
    pm = QPixmap(n, n)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        k = n / 24.0
        _paint(p, name, k, color, max(1.2 * ratio, 1.8 * k))
    finally:
        p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def icon(name: str, size: int = 18, color: str = ""):
    """線のアイコン。size は 100% の時の px。色を省くとテーマの本文色（使えない時は薄い色）。"""
    from core.compat import QIcon
    name = GLYPHS.get(name, name)
    if name not in SHAPES:
        return QIcon()
    n = dpx(size)
    key = (name, n, color, current_mode())
    hit = _cache.get(key)
    if hit is not None:
        return hit
    v = qss_vars()
    ic = QIcon()
    for ratio in (1.0, 2.0):
        ic.addPixmap(pixmap(name, n, color or v["on_surface_variant"], ratio), QIcon.Normal)
        ic.addPixmap(pixmap(name, n, v["on_primary"], ratio), QIcon.Normal, QIcon.On)   # 塗りの上
        ic.addPixmap(pixmap(name, n, v["on_surface_dim"], ratio), QIcon.Disabled)
    _cache[key] = ic
    return ic


def set_icon(button, name: str, size: int = 18, color: str = ""):
    """ボタンに線のアイコンを付ける（文字は変えない）。"""
    from core.compat import QSize
    button.setIcon(icon(name, size, color))
    button.setIconSize(QSize(dpx(size), dpx(size)))
    return button


def icon_only(button, name: str, tip: str = "", size: int = 18, color: str = ""):
    """アイコンだけのボタンにする。説明はマウスを乗せた時と読み上げに出す。"""
    button.setText("")
    set_icon(button, name, size, color)
    if tip:
        button.setToolTip(tip)
        button.setAccessibleName(tip)
    return button


def split_glyph(text: str):
    """先頭の記号と残りの文に分ける。"💾 保存" → ("save", "保存")。記号が無ければ ("", 文)。"""
    head, _sp, rest = text.strip().partition(" ")
    if head in GLYPHS:
        return GLYPHS[head], rest.strip()
    return "", text


def face(button, text: str, size: int = 0, color: str = "", primary: bool = False):
    """ボタンの顔を付ける。先頭の記号は線のアイコンにし、残りがあれば右に添える。

    primary=True は «そのまとまりでいちばん大事な操作»（紫）。1 つの群に 1 つまで。"""
    from core.compat import Qt
    name, rest = split_glyph(text)
    if primary:
        button.setObjectName("primary")
        color = color or qss_vars()["on_primary"]
    button.setText(rest)
    if name:
        set_icon(button, name, size or (16 if rest else 18), color)
        if rest and hasattr(button, "setToolButtonStyle"):
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    button.setProperty("mfmIcon", name)
    return button
