# -*- coding: utf-8 -*-
"""Maya の中で開く窓は 1 つだけ（2026-12-26、ユーザー報告は plsPlayblaster）。

開いたまま上書き導入してモジュールが捨てられても、窓が 2 つにならない。Maya は起動せず、
普通の窓を «Maya のメインウィンドウ» として渡す。"""
import os
import sys
import types
from _common import QTest, finish, flush_deleted, run, tmpdir

from core.compat import QDialog, QMainWindow, QProgressDialog, is_alive

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NAME = "mfmMainWindow"
fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


class Host(QMainWindow):
    """«Maya のメインウィンドウ» 役。部品を丸ごとたどる呼び方をされたら覚えておく。"""
    walked = []

    def children(self):
        self.walked.append("children")
        return super().children()

    def findChildren(self, *a, **k):
        if len(a) < 2 or not a[1]:
            self.walked.append("findChildren")
        return super().findChildren(*a, **k)


def pointer(w):
    try:
        from shiboken6 import getCppPointer
    except ImportError:
        from shiboken2 import getCppPointer
    return getCppPointer(w)[0]


def reinstall():
    """上書き導入・MFM_RELOAD と同じく、ツールのモジュールを全部捨てる。"""
    for n in list(sys.modules):
        if n == "main" or n in ("core", "ui") or n.startswith(("core.", "ui.")):
            f = getattr(sys.modules[n], "__file__", "") or ""
            if os.path.abspath(f).startswith(ROOT):
                del sys.modules[n]


def open_mfm():
    import main
    w = main.show_in_maya()
    QTest.qWait(300)
    flush_deleted()
    QTest.qWait(50)
    return w


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    host = Host()
    host.show()
    om = types.ModuleType("maya.OpenMayaUI")
    om.MQtUtil = type("MQtUtil", (), {"mainWindow": staticmethod(lambda: pointer(host))})
    sys.modules.setdefault("maya", types.ModuleType("maya"))
    sys.modules["maya.OpenMayaUI"] = om
    # 数え方は «Maya の子の、MFM の窓»。直す前の版（名前が無い）でも同じに数えられる
    mine = lambda: [c for c in QMainWindow.children(host) if isinstance(c, QMainWindow)
                    and c.windowTitle().startswith("Maya File Manager")]
    named = lambda: host.findChildren(QMainWindow, NAME)

    a = open_mfm()
    check(len(mine()) == 1 and len(named()) == 1, "1 回目: 窓は 1 つ（%d）" % len(mine()))
    check(open_mfm() is a and len(mine()) == 1, "もう一度開くと、同じ窓が前に出る")

    counts = []
    for _ in range(5):
        reinstall()
        open_mfm()
        counts.append((len(mine()), len(named())))
    check(counts == [(1, 1)] * 5, "入れ直して開くのを 5 回: いつも 1 つ %r" % counts)

    # ✕ で閉じた後
    mine()[0].close()
    w = open_mfm()
    check(w.isVisible() and len(mine()) == 1, "閉じた後にもう一度開くと、窓が出る")

    # 言語などを変えて作り直した後
    w._relaunch_ui()
    for _ in range(40):              # 混んでいると作り直しに時間がかかる
        QTest.qWait(200)
        flush_deleted()
        if len(named()) == 1 and named()[0] is not w:
            break
    check(len(named()) == 1 and named()[0] is not w, "作り直した窓も Maya の子（%d）" % len(named()))
    reinstall()
    w = open_mfm()
    check(len(mine()) == 1, "作り直しの後に入れ直して開いても 1 つ（%d）" % len(mine()))

    # 目印の無い前の版の窓
    w.setObjectName("")
    reinstall()
    w = open_mfm()
    check(len(mine()) == 1 and len(named()) == 1, "目印の無い前の版の窓も片付く（%d）" % len(mine()))

    # 前の版で言語を変えた後は、目印が無いうえに Maya の子でもない
    w.setObjectName("")
    w.setParent(None, w.windowFlags())
    w.show()
    reinstall()
    n = open_mfm()
    check(not is_alive(w) and n.isVisible() and len(mine()) == 1, "Maya の子から外れた前の版の窓も片付く")
    w = n
    check(getattr(w, "_maya_parent", None) is not None, "Maya のメインウィンドウの包みを持ち続ける")
    other = QMainWindow(host)
    other.setWindowTitle("Maya File Manager に似た別の窓")
    from ui import maya_window as mw
    check(other not in mw.existing(host), "別のツールの窓には触らない")
    other.setParent(None)
    check(not Host.walked, "Maya の部品を丸ごとたどらない %r" % sorted(set(Host.walked)))

    # ファイル処理の途中
    p = QProgressDialog("コピー", "キャンセル", 0, 0, w._areas[0].browser)
    canceled = []
    p.canceled.connect(lambda: canceled.append(1))
    reinstall()
    check(open_mfm() is w and w.isVisible() and len(mine()) == 1 and not canceled,
          "処理の途中なら前の窓を残し、処理も止めない")
    p.setParent(None)
    p.deleteLater()
    flush_deleted()

    # 書きかけの道具窓が閉じるのを断った
    class Stubborn(QDialog):
        ok = False

        def closeEvent(self, e):
            e.accept() if self.ok else e.ignore()
    d = Stubborn(w)
    d.show()
    reinstall()
    check(open_mfm() is w and d.isVisible() and len(mine()) == 1, "書きかけを残すと答えたら前の窓を残す")
    # 本体が断った
    Stubborn.ok = True
    type(w).closeEvent, keep = (lambda self, e: e.ignore()), type(w).closeEvent
    reinstall()
    check(open_mfm() is w and w.isVisible() and len(mine()) == 1, "本体が断ったら前の窓を残す")
    type(w).closeEvent = keep
    reinstall()
    n = open_mfm()
    check(n is not w and len(mine()) == 1, "断る理由が無くなれば入れ替わる")

    # コンパクトで畳んでいる時
    n._compact().set_active(True, reason="test")
    QTest.qWait(400)
    reinstall()
    open_mfm()
    from core.compat import QApplication
    pucks = [x for x in QApplication.topLevelWidgets()
             if x.objectName() == "mfmCompactPuck" and x.isVisible()]
    check(len(mine()) == 1 and len(pucks) <= 1, "畳んでいても 1 つ（窓 %d・パック %d）" % (len(mine()), len(pucks)))


tmpdir()
run(step, delay=200, timeout=120000)
