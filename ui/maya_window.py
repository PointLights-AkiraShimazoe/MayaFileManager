# -*- coding: utf-8 -*-
"""Maya の中で開く窓を 1 つに保つ（2026-12-26）。

«前の窓» を main モジュールの変数だけで覚えていると、上書き導入や MFM_RELOAD で
モジュールが捨てられた後に開いた時、前の窓を見失って 2 つ目ができる。Maya のメイン
ウィンドウの下を objectName で探し、前の窓を片付けてから新しい窓を作る。
QApplication.topLevelWidgets() は使わない（消えかけの部品に触れて Maya が落ちることがある）。
"""
from core.diag import swallow as _swallow
from core.compat import QDialog, QProgressDialog, Qt, QWidget, is_alive

WINDOW_NAME = "mfmMainWindow"        # 版が変わっても変えない（前の版の窓を探す目印）
# 目印の無い版の見分け方
_OLD_CLASS, _OLD_MODULE, _OLD_TITLE = "MainWindow", "ui.main_window", "Maya File Manager"


def maya_main_window():
    """Maya のメインウィンドウ。無ければ None。"""
    try:
        from maya.OpenMayaUI import MQtUtil
        try:
            from shiboken6 import wrapInstance
        except ImportError:
            from shiboken2 import wrapInstance
        ptr = MQtUtil.mainWindow()
        return wrapInstance(int(ptr), QWidget) if ptr else None
    except Exception as _e:
        _swallow(_e, "ui/maya_window.py maya_main_window")
        return None


def attach(win, parent):
    """Maya のメインウィンドウの子にする（窓のまま。Maya の後ろに隠れず、次に探せる）。"""
    if parent is not None and is_alive(parent):
        win.setParent(parent, win.windowFlags())
        win._maya_parent = parent      # 包みを途中で捨てない（窓と同じだけ持つ）


def _unnamed():
    """目印の無い前の版（2026-12-26 より前）の窓。

    Maya の部品を Qt でたどると、関係ない部品まで Python に包んでしまい、ほかの
    ツールの部品が後で «already deleted» になることがある。MFM の窓は Python で
    作った物なので、Python のオブジェクトの一覧から、型の名前だけで選ぶ。"""
    import gc
    out = []
    for o in gc.get_objects():
        t = type(o)
        if t.__name__ != _OLD_CLASS or t.__module__ != _OLD_MODULE:
            continue
        try:
            if is_alive(o) and not o.objectName() and o.windowTitle().startswith(_OLD_TITLE):
                out.append(o)
        except (RuntimeError, AttributeError):
            continue
    return out


def existing(parent):
    """Maya の中に残っている MFM の窓。目印の無い前の版の窓も含む。

    parent の children() や、名前なしの findChildren は使わない（_unnamed の説明）。"""
    if parent is None:
        return []
    out = [w for w in parent.findChildren(QWidget, WINDOW_NAME) if is_alive(w)]
    return out + [w for w in _unnamed() if w not in out]


def _compact(win):
    c = getattr(win, "_compact_ctl", None)
    return c if c is not None and c.is_active() else None


def is_open(win) -> bool:
    """人から見て開いているか（コンパクトで畳んでいる時も開いている）。"""
    try:
        return is_alive(win) and (win.isVisible() or _compact(win) is not None)
    except RuntimeError:
        return False


def bring_front(win):
    try:
        c = _compact(win)
        if c is not None:
            c.expand()               # 素の show() ではパックと本体が両方出たままになる
            return
        win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        win.show()
        win.raise_()
        win.activateWindow()
    except RuntimeError:
        pass


def _close(win) -> bool:
    """win を閉じて外す。閉じてはいけない時は False（窓には触らない）。"""
    try:
        # コピー・移動・元に戻すの途中。終わると消えるので、あれば処理中
        if win.findChildren(QProgressDialog):
            return False
        # 道具窓は «書きかけを破棄しますか» を自分で聞く。断られたら本体も閉じない
        for d in win.findChildren(QDialog):
            if is_alive(d) and d.isWindow() and d.isVisible():
                d.close()
                if is_alive(d) and d.isVisible():
                    return False
        if not is_alive(win):
            return True
        if not win.close():
            return False
        win.setParent(None)
        win.deleteLater()
    except RuntimeError:
        pass                         # 途中で C++ 側が消えた＝もう無い
    return True


def replace_existing(wins):
    """前の窓を片付ける。閉じられない窓があれば、それを返す（新しい窓は作らない）。"""
    for w in wins:
        if is_alive(w) and not _close(w):
            return w
    return None
