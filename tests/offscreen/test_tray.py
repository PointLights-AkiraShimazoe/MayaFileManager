# -*- coding: utf-8 -*-
"""通知領域に残る・Windows と同時に開始（2026-12-28）。

本物の通知領域と本物の自動起動の登録には触らない（アイコンも winreg も偽物）。Maya も使わない。
"""
import os
import subprocess
import sys
import types

from _common import QTest, ROOT, app, finish, run, sm
from test_standby_chip import LOAD, Fake, st
from core import autostart, standby as sb
from core.compat import QObject, Signal

fails = []
KEEP = []                    # 使い終えた窓。途中で捨てると、終わる時に Qt の中で落ちる


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


class Icon(QObject):
    """QSystemTrayIcon の代わり。"""
    activated, messageClicked = Signal(object), Signal()
    Trigger, DoubleClick = 3, 2
    there, live = True, []

    def __init__(self, icon, parent):
        super().__init__(parent)
        self.tip, self.told, self.menu = "", [], None

    isSystemTrayAvailable = staticmethod(lambda: Icon.there)
    def show(self): Icon.live.append(self)
    def hide(self): Icon.live.remove(self) if self in Icon.live else None
    def setToolTip(self, t): self.tip = t
    def setContextMenu(self, m): self.menu = m
    def showMessage(self, *a): self.told.append(a)


class Reg:
    """winreg の代わり。"""
    HKEY_CURRENT_USER, REG_SZ, KEY_SET_VALUE = "HKCU", 1, 2

    def __init__(self):
        self.v, self.writes = {}, 0

    def OpenKey(self, root, path, *_a):
        assert (root, path) == ("HKCU", autostart.RUN)
        return self

    CreateKey = OpenKey
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def QueryValueEx(self, _k, name):
        if name not in self.v:
            raise FileNotFoundError(name)
        return self.v[name], 1

    def SetValueEx(self, _k, name, _r, _t, val):
        self.v[name] = val
        self.writes += 1

    def DeleteValue(self, _k, name):
        del self.v[name]

    def EnumValue(self, _k, i):
        try:
            name = list(self.v)[i]
        except IndexError:
            raise OSError(259)
        return name, self.v[name], 1


def step():
    try:
        _registry()
        _settle()
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    app.__dict__.pop("quit", None)       # 偽物のままだと、試験ごと終われない
    for w in KEEP:                       # 裏起動がオンの窓は、終了の求めを断る
        w._tray.leave()
    finish(not fails)


def _registry():
    reg, conf = Reg(), {}
    s = type("S", (), {"get": lambda self, k, d=None: conf.get(k, d)})()
    was = autostart.can, sys.executable
    autostart.can = lambda: True
    try:
        for a, b, want in ((0, 0, False), (1, 0, False), (0, 1, False), (1, 1, True)):
            conf.update({autostart.KEY: bool(a), sb.KEY: bool(b)})
            autostart.sync(s, reg)
            check((autostart.NAME in reg.v) == want, "自動起動 %d・裏起動 %d → 登録 %s" % (a, b, want))
        check(reg.v[autostart.NAME] == '"%s" --tray' % os.path.abspath(sys.executable), "空白のあるパスでも動く形で書く")
        autostart.sync(s, reg)
        check(reg.writes == 1, "変わっていなければ書かない")
        reg.v.update({"MayaFileManager-0942check4": "x", "Other": "y"})
        autostart.sync(s, reg)
        check(sorted(reg.v) == [autostart.NAME, "Other"], "確認用の EXE の古い登録だけを消す")
        del reg.v["Other"]
        sys.executable = r"C:\New Place\MayaFileManager.exe"
        autostart.sync(s, reg)
        check(reg.v[autostart.NAME] == r'"C:\New Place\MayaFileManager.exe" --tray', "EXE を動かしたら、次に開いた時に書き直す")
        conf[autostart.KEY] = False
        sys.executable = r"C:\Check\MayaFileManager.exe"
        autostart.sync(s, reg)
        check(autostart.NAME in reg.v, "別の場所の EXE の登録は、オフの側からは消さない")
        sys.executable = r"C:\New Place\MayaFileManager.exe"
        autostart.sync(s, reg)
        check(not reg.v, "オフにすると登録が消える")
        autostart.can = was[0]
        conf[autostart.KEY] = True
        autostart.sync(s, reg)
        check(not reg.v and not autostart.can(), "ソースから動かしている時は登録しない")
    finally:
        autostart.can, sys.executable = was
    with open(os.path.join(ROOT, "build_tools", "installer.iss"), encoding="utf-8") as f:
        t = f.read()
    check('ValueName: "%s"; Flags: uninsdeletevalue' % autostart.NAME in t and "/F /T" not in t,
          "アンインストールで登録を消す。人の Maya まで終わらせる /T は使わない")


def _settle():
    cpu = [(0, 0)]
    s = autostart.Settle(lambda: cpu[0])
    ans = []
    for sec, idle, total in ((1, 90, 100), (31, 100, 200), (36, 110, 300), (41, 200, 400)):
        s._t0 = autostart.time.monotonic() - sec
        cpu[0] = (idle, total)
        ans.append(s.done())
    check(ans == [False, False, False, True], "30 秒たち、CPU が空いてから用意を始める %r" % ans)
    s._t0 = autostart.time.monotonic() - 301
    check(s.done(), "忙しいままでも 5 分で始める")
    check(autostart._cpu_times()[1] > 0, "本物の CPU の時間が読める")


def _step():
    from pathlib import Path
    from core import maya_version as mv, win_front
    from core.single_instance import SingleInstance
    from ui import tray as tr_mod
    from ui.main_window import MainWindow
    # QtWidgets の方を替えると PySide の中で落ちるので、ui/tray.py にだけ偽物を見せる
    tr_mod.QtWidgets = types.SimpleNamespace(QSystemTrayIcon=Icon)
    fake = Fake()
    fake.starts = []
    fake.start = fake.starts.append
    sb.host = lambda make=True: fake
    sb.bridge_problem = lambda *a, **k: ""
    quits, qapp = [], app
    qapp.quit = lambda: quits.append(1)
    qapp.setQuitOnLastWindowClosed(True)
    sm.set(sb.KEY, False)

    def make():
        w = MainWindow(sm)
        KEEP.append(w)
        w._maybe_offer_maya_bridge = lambda: None
        w._maya_inst = mv.MayaInstallation(2024, Path("C:/x/2024/bin/maya.exe"))
        return w

    # ── 裏起動がオフ: アイコンは無く、× は今までどおり終わる ──
    w = make()
    w.show()
    QTest.qWait(50)
    check(not Icon.live and w.close() and not w.isVisible() and not w._tray.away, "オフの時の × は、今までどおり閉じる")

    # ── オン: × で残り、裏の Maya と補充は続く ──
    w = make()
    w.show()
    t, ctl = w._tray, w._standby
    check(ctl.set_enabled(True) and len(Icon.live) == 1, "オンにするとアイコンが出る")
    icon = Icon.live[0]
    fake.s = st("ready", load=LOAD, pid=77)
    ctl.refresh()
    check("準備完了" in icon.tip and "1.5 GB・0%" in icon.tip and len(icon.tip) <= 127, "アイコンの説明に状態と負荷 %r" % icon.tip)
    stops = []
    fake.stop = lambda: stops.append(1)
    n = len(fake.starts)
    check(not w.close() and not w.isVisible() and t.away and not quits, "オンの時の × は、窓だけを閉じて残る")
    check(not stops and len(fake.starts) == n and ctl._show.isActive(), "残っている間も、裏の Maya を止めも作り直しもしない")
    check(not qapp.quitOnLastWindowClosed(), "残った小さな窓が閉じても、アプリは終わらない")
    fake.s = st("preparing", pid=78, step="loading")
    ctl._since -= 30
    QTest.qWait(700)
    check("準備中 3" in icon.tip and 78 in sb.MINE, "しまっている間も状態を追う %r" % icon.tip)
    fake.s = st("ready", load=LOAD, pid=78)
    icon.activated.emit(Icon.Trigger)
    check(w.isVisible() and not t.away and ctl._chip._texts[0].startswith("1.5 GB"), "アイコンを押すと戻り、すぐ今の状態が出る")
    w.close()
    check(len(icon.told) == 1, "残った事を知らせるのは最初の 1 回だけ（%d）" % len(icon.told))
    win_front.bring(w)
    check(w.isVisible() and not t.away, "もう一度起動した時も、同じ窓が戻る")

    # ── 最小化・コンパクト ──
    c = w._compact()
    c.set_active(True)
    ctl.refresh()
    check(c._puck.mark.isVisible() and "準備完了" in c._puck.mark.toolTip() and "1.5 GB" in c._puck.mark.toolTip(),
          "コンパクトでも印が出て、負荷は説明で読める")
    wide = c._puck.width()
    w.close()
    check(t.away and not c._puck.isVisible() and not c._timer.isActive(), "コンパクトから閉じても、パックを残さない")
    t.open()
    check(w.isVisible() and c.is_expanded() and c._timer.isActive(), "戻すと開く")
    c.set_active(False)
    w.showMinimized()
    fake.s = st("preparing", pid=79)
    QTest.qWait(700)
    check(79 in sb.MINE and not stops, "最小化の間も、状態を追い続ける")
    w.showNormal()

    # ── メニュー ──
    t._fill()
    check([a.text() for a in icon.menu.actions() if a.text()] == ["開く", "裏起動", "終了"], "メニューは 開く・裏起動・終了")
    w.close()
    t._toggle(False)
    QTest.qWait(50)
    check(w.isVisible() and not Icon.live and not ctl.on() and not quits, "しまっている間にオフにすると、窓を見せてアイコンを消す")
    ctl.refresh()
    c.set_active(True)
    check(not c._puck.mark.isVisible() and c._puck.width() < wide, "オフならコンパクトの印も場所も無い")
    c.set_active(False)
    ctl.set_enabled(True)
    w.close()
    t.quit()
    check(quits and not Icon.live and not w.isVisible(), "«終了» で本当に終わる")

    # ── Windows の終了・更新は止めない ──
    del quits[:]
    w = make()
    w.show()
    w._tray._session_end()
    check(w.close() and not w._tray.away, "Windows の終了の時は、残らずに閉じる")
    w = make()
    w.show()
    tr_mod.quit_window(w)
    check(quits and not w.isVisible() and not w._tray.away, "更新の時も、残らずに終わる")

    # ── 言語やテーマの切り替え（窓の作り直し）で残らない ──
    w = make()
    w.show()
    w._rebuilding = True
    check(w.close() and not w._tray.away, "窓の作り直しでは、前の窓を残さない")
    w._tray._icon.hide()

    # ── Windows と同時に開始 ──
    import main
    del fake.starts[:]
    sm.set("compact_mode", True)
    sb.SETTLE, sb.STARTED = autostart.Settle(lambda: None), None       # PC を起動した直後と同じ
    fake.s = {}
    w = main._open_main_window(sm, quiet=True)
    KEEP.append(w)
    w._maybe_offer_maya_bridge = lambda: None
    seen = []
    for _i in range(12):
        QTest.qWait(200)
        seen.append([x for x in qapp.topLevelWidgets() if x.isVisible()])
    check(not any(seen) and w._tray.away, "窓を 1 つも出さずに始まる %r" % [x for x in seen if x][:1])
    w._maya_inst = mv.MayaInstallation(2024, Path("C:/x/2024/bin/maya.exe"))
    w._standby.sync()
    check(not fake.starts and "落ち着くのを" in "".join(w._standby.now["tip"]), "落ち着くまでは用意を始めず、理由を説明に出す")
    sb.SETTLE._t0 -= 1000
    w._standby._looked = 0
    w._standby.refresh()
    QTest.qWait(50)
    check(len(fake.starts) == 1 and sb.SETTLE is None, "落ち着いたら 1 回だけ始める（%d）" % len(fake.starts))
    w._tray.open()
    check(w.isVisible(), "後から開ける")

    # ── インストーラーからの «終わって»（本物の名前付きパイプ・試験用の名前） ──
    key, got = "mfm-test-tray-%d" % os.getpid(), []
    one = SingleInstance(key)
    check(one.acquire(), "試験用の名前で待ち受ける")
    one.set_second_launch_handler(lambda g=None: got.append("raise"))
    one.on_quit = lambda: got.append("quit")
    p = subprocess.Popen('cmd /C "echo quit> \\\\.\\pipe\\%s"' % key, creationflags=0x08000000)
    for _i in range(40):
        QTest.qWait(50)
        if got:
            break
    p.wait(5)
    check(got == ["quit"], "インストーラーと同じ書き方で終わる（%r）" % got)


if __name__ == "__main__":
    run(step, timeout=90000)
