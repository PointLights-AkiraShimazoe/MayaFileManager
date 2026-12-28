# -*- coding: utf-8 -*-
"""画面の大きさ（全ツール共通の UI の決まり、2026-12-26）。

  倍率 = 自動（Maya の倍率 ÷ Qt が既に掛けた倍率）× 使う人の選択（75〜150%）

- 寸法は 100% の時の値で書き、dpx() / dcss() / Dpx を必ず通す。
- OS の拡大は Qt が掛けるので、ここでは掛けない。Qt 全体・OS の設定は変えない。
- 使う人が別に選ぶ値（サムネイルの大きさ等）には掛けない。
名前を px にしないのは、画面の側に px という引数・変数が多いため。
"""
import re

PERCENTS = (75, 85, 100, 115, 125, 150)
DEFAULT_PERCENT = 100
BASE_FONT = 13
KEY = "ui_scale_percent"

_percent = DEFAULT_PERCENT
_auto = None


def normalize(value) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return DEFAULT_PERCENT
    return min(PERCENTS, key=lambda p: abs(p - v))


def saved_percent(sm) -> int:
    try:
        return normalize(sm.get(KEY, DEFAULT_PERCENT))
    except Exception:
        return DEFAULT_PERCENT


def percent() -> int:
    return _percent


def set_percent(value) -> int:
    global _percent, _auto
    _percent = normalize(value)
    _auto = None                 # 別の画面へ移っているかもしれないので測り直す
    return _percent


def combine(host, ratio, logical_dpi, host_font_px):
    """自動の倍率の計算だけ（テストできるように分けてある）。

    host: Maya が目指す倍率（Maya の外は None）/ ratio: Qt が既に掛けた倍率
    logical_dpi: Qt の論理 DPI / host_font_px: Maya の標準の文字の px"""
    if not host:
        return min(3.0, max(1.0, (logical_dpi or 96.0) / 96.0))
    k = max(1.0, host / max(0.5, ratio or 1.0), (host_font_px or 0) / float(BASE_FONT))
    return min(3.0, k)


def _host_scale():
    try:
        from maya import cmds
        v = float(cmds.mayaDpiSetting(query=True, realScaleValue=True))
        if v > 0:
            return v
    except Exception:
        pass
    try:
        import maya.OpenMayaUI as omui
        return float(omui.MQtUtil.dpiScale(1.0)) or None
    except Exception:
        return None


def auto_scale() -> float:
    global _auto
    if _auto is None:
        from core.compat import QApplication, QtGui
        app = QApplication.instance()
        if app is None:
            return 1.0           # まだ Qt が無い。値は覚えない
        if app.platformName() == "offscreen":
            _auto = 1.0          # 画面の無い実行（テスト）は DPI が当てにならない
            return _auto
        ratio, dpi, font = 1.0, 96.0, 0
        scr = app.primaryScreen()
        if scr is not None:
            ratio, dpi = scr.devicePixelRatio(), scr.logicalDotsPerInch()
        host = _host_scale()
        if host:
            font = QtGui.QFontInfo(app.font()).pixelSize()
        _auto = combine(host, ratio, dpi, font)
    return _auto


def factor() -> float:
    return auto_scale() * _percent / 100.0


def dpx(value) -> int:
    """100% の時の px を今の倍率にする。0 は 0、±1 の線は細いまま。"""
    if -1 <= value <= 1:
        return int(value)
    n = max(1, int(round(abs(value) * factor())))
    return n if value > 0 else -n


def undpx(value) -> int:
    """今の px を 100% の時の値へ戻す（保存用）。"""
    return int(round(value / factor()))


class Dpx(object):
    """クラスの寸法の定数用。読むたびに今の倍率の値を返す。"""

    def __init__(self, value):
        self.value = value

    def __get__(self, obj, owner=None):
        return dpx(self.value)


_PX = re.compile(r"url\([^)]*\)|(?<![\w.#-])(-?\d+(?:\.\d+)?)px\b")


def dcss(text: str) -> str:
    """スタイルシートの px を換算する。1px の線は細いまま、url() の中は触らない。"""
    def sub(m):
        if m.group(1) is None:
            return m.group(0)
        v = float(m.group(1))
        return "%dpx" % (int(v) if abs(v) <= 1 else dpx(v))
    return _PX.sub(sub, text or "")


def _room(widget):
    """その窓が載る画面の広さ。"""
    from core.compat import QApplication
    try:
        scr = widget.screen() if hasattr(widget, "screen") else None
        scr = scr or QApplication.primaryScreen()
        g = scr.availableGeometry()
        return max(320, g.width() - 40), max(240, g.height() - 60)
    except Exception:
        return 100000, 100000


def fit_resize(widget, w, h):
    """100% の時の大きさで窓を開く。画面からはみ出す時は画面に収める。"""
    rw, rh = _room(widget)
    widget.resize(min(dpx(w), rw), min(dpx(h), rh))


def fit_minimum(widget, w=0, h=0):
    """窓の最小の大きさ。拡大した時に画面より大きくならないようにする。"""
    rw, rh = _room(widget)
    if w:
        widget.setMinimumWidth(min(dpx(w), rw))
    if h:
        widget.setMinimumHeight(min(dpx(h), rh))
