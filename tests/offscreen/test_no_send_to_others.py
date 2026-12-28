# -*- coding: utf-8 -*-
"""試験が、人の使っている Maya へ何も送らないこと（2026-12-26）。Maya は使わない。

別プロセスの «偽の受け口»（_fake_maya.py）を人の Maya に見立て、つながりと届いた中身を全て記録させる。
見張り（_maya_guard.py）が無ければ届く事を先に確かめ、有れば何も届かない事を確かめる。"""
import json
import os
import subprocess
import sys
import time

if sys.platform != "win32":
    print("ALL OK（Windows だけの試験）")
    raise SystemExit(0)

from _common import QTest, finish, run, sm, tmpdir
from _maya_guard import Guard, _real, empty_settings, leftovers, listeners

fails, kids = [], []
here = os.path.dirname(os.path.abspath(__file__))


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def until(fn, sec=10.0):
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        QTest.qWait(20)
    return bool(fn())


class Fake:
    """人の Maya に見立てた受け口。"""

    def __init__(self, port, folder):
        self.port, self.log = port, os.path.join(folder, "fake_%d.txt" % port)
        self.proc = subprocess.Popen([sys.executable, os.path.join(here, "_fake_maya.py"), str(port), self.log],
                                     creationflags=0x08000000)
        kids.append(self.proc)
        assert until(lambda: bool(self.lines())), "偽の受け口が起動しない"
        # mayapy は子の Python を起こすことがある。聞いている本人の番号は受け口の記録から取る
        self.pid = int(self.lines()[0].split()[1])

    def lines(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def got(self):
        return self.lines()[1:]


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    Guard.uninstall()
    for p in kids:
        p.kill()
    finish(not fails)


def _step():
    from core import maya_bridge as mb, blender_bridge as bl
    from core.compat import QMessageBox
    from ui import main_window_dcc as mwd
    from ui.main_window import MainWindow
    folder = tmpdir()
    test_ports = set(mb.PORT_RANGE) | set(bl.PORT_RANGE)
    outside = mb.PORT_RANGE[-1] + 1                     # 試験用でない番号 = 前につないだ人の Maya
    assert outside not in test_ports
    human = Fake(outside, folder)
    mine = Fake(mb.PORT_RANGE[4], folder)               # 自分が起動した Maya に見立てる
    others = [human]

    asked, launched = [], []
    QMessageBox.question = staticmethod(lambda _p, t, x, *a: (asked.append(x), QMessageBox.No)[1])
    mwd.launch_maya = lambda *a, **k: launched.append(a)
    scene = os.path.join(folder, "one.ma")
    with open(scene, "w", encoding="utf-8") as f:
        f.write('//Maya ASCII 2027 scene\nrequires maya "2027";\n')

    def window(port, standby=False):
        from core import standby as sb
        from core import dcc_target as dt
        sm.set("maya_command_port", port, save=False)
        # 製品は選んでいない Maya へは送らない。ここで見るのは試験の見張りなので、選んだ事にしておく
        sm.set(dt.KEY, [port, *dt.owner(port)] if port else [], save=False)
        sm.set(sb.KEY, standby, save=False)
        w = MainWindow(sm)
        w._maybe_offer_maya_bridge = lambda: None
        w._sm.set(w.STALE_CHECK_KEY, False, save=False)
        w._dcc_send_log = None
        return w

    def openit(w):
        """画面から «開く» をした時と同じ入口。"""
        w._maya_send_or_prompt("print('open one.ma')", "開く one.ma", opens=True)
        QTest.qWait(1200)

    # ── 見張りが無いと届く（この試験が事故を再現できている証拠。相手は偽の受け口だけ）──
    Guard.uninstall()
    w = window(outside)
    openit(w)
    check(any(x.startswith("DATA") and "one.ma" in x for x in human.got()),
          "見張り無し: 設定に残った番号へ «開く» が届いてしまう（事故の再現）")
    w.close()

    def fresh():
        g = Guard(test_ports, stop=lambda why: stops.append(why))
        g.allow(os.getpid())
        g.allow(mine.pid)
        g.install()
        return g

    def silent(title, act, who):
        """act の間に、人の Maya に見立てた物へ何も届かず、who の番号を理由に試験が止まること。"""
        QTest.qWait(1500)                               # 前の窓の後始末が混ざらないように待つ
        before, n = [len(x.got()) for x in others], len(stops)
        g = fresh()
        act()
        QTest.qWait(300)
        check([len(x.got()) for x in others] == before, title + ": つながりも中身も 1 つも届かない")
        check(len(stops) == n + 1 and "番号 %d " % who.port in g.stopped, title + ": その番号を理由に 1 回だけ止まる")
        c = len(mine.got())
        mb.MayaBridge(mine.port).send_python("1", timeout=0.5)
        check(len(mine.got()) == c, title + ": 止めた後は、許した相手にも送らない")
        Guard.uninstall()
    stops = []

    # ── 1. 設定に、前につないだ番号が残っている ──
    def stored():
        w = window(outside)
        openit(w)
        w.close()
    silent("設定に番号が残っている", stored, human)

    # ── 2. 裏起動がオンでも使えず、普通の «開く» に落ちる ──
    def fallback():
        w = window(outside, standby=True)
        w._standby.problem = "試験: 使えない"
        check(w._standby.on() and not w._standby.usable(), "裏起動はオンだが使えない状態")
        openit(w)
        w.close()
    silent("裏起動が使えず普通の «開く» に落ちる", fallback, human)

    # ── 3. 自動で探す ──
    near = Fake(mb.PORT_RANGE[2], folder)               # 試験用の番号の中にいる他人
    others.append(near)

    def scan():
        w = window(0)
        w._scan_running["maya"] = False
        w._refresh_maya_connections()
        until(lambda: not w._scan_running.get("maya"))
        openit(w)
        w.close()
    silent("自動で探す", scan, near)

    # ── 4. つないだ後に相手が入れ替わっていたら、送る直前に止める ──
    def swapped():
        s = __import__("socket").socket()
        _real["connect"](s, ("127.0.0.1", near.port))   # 先につながっていた形を作る
        try:
            s.sendall(b"open")
            check(False, "送る直前に止まる")
        except ConnectionRefusedError:
            check(True, "送る直前に止まる")
        s.close()
    b = len(near.got())
    g = fresh()
    swapped()
    QTest.qWait(300)
    check(not [x for x in near.got()[b:] if x.startswith("DATA")] and g.stopped, "送る直前の確認: 中身は届かない")
    Guard.uninstall()

    # ── 許した相手へは届く（何もかも止めているのではない）──
    g = fresh()
    ok, rep = mb.MayaBridge(mine.port).send_python("'MFMID'", timeout=2)
    check(ok and str(mine.pid) in str(rep) and not g.stopped, "自分が起動した Maya（pid と番号が合う）へは届く")
    check(mb.MayaBridge(mb.PORT_RANGE[6]).is_connected(0.2) is False and not g.stopped,
          "誰も聞いていない番号は、つながらないだけで止めない")
    g.pids[mine.pid] = -1                                # 同じ pid でも起動時刻が違う = 別のプロセス
    check(g.judge(mine.port)[0] is False, "pid が同じでも起動時刻が違えば通さない")
    Guard.uninstall()

    # ── 候補の一覧に入らない ──
    g = Guard(test_ports)
    g.allow(mine.pid)
    table = listeners()
    allowed = sorted(p for p in table if g.judge(p)[0])
    check(allowed == [mine.port], "この PC で聞いている %d 個の番号のうち、通すのは自分の 1 つだけ %r" % (len(table), allowed))

    # ── 試験用の設定は空から作る ──
    d = empty_settings(os.path.join(folder, "settings"))
    check(os.listdir(d) == [] and leftovers(d) == [], "試験用の設定の置き場は空")
    with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"maya_command_port": 20262}, f)
    check(leftovers(d) == [("settings.json", "maya_command_port", 20262)], "番号が残っていれば見つける")
    try:
        empty_settings(d)
        check(False, "既にある置き場は使わない")
    except OSError:
        check(True, "既にある置き場は使わない")
    check(not launched, "Maya は 1 度も起動していない")


run(step, timeout=90000)
