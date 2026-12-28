# -*- coding: utf-8 -*-
"""選んでいない Maya・Blender へ、中身を変える命令を送らないこと（2026-12-26）。Maya は使わない。

別プロセスの «偽の受け口»（_fake_maya.py）を Maya に見立て、届いた中身を全て記録させて見る。"""
import os
import subprocess
import sys
import time

if sys.platform != "win32":
    print("ALL OK（Windows だけの試験）")
    raise SystemExit(0)

import _common
from _common import QTest, app, finish, run, sm, tmpdir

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
    n = 0

    def __init__(self, port, scene, folder):
        Fake.n += 1
        self.port, self.scene, self.log = port, scene, os.path.join(folder, "fake_%d.txt" % Fake.n)
        self.proc = subprocess.Popen([sys.executable, os.path.join(here, "_fake_maya.py"), str(port), self.log, scene],
                                     creationflags=0x08000000)
        kids.append(self.proc)
        assert until(lambda: bool(self.lines())), "偽の受け口が起動しない"
        self.pid = int(self.lines()[0].split()[1])
        _common._GUARD.allow(self.pid)
        open(self.log + ".go", "w").close()
        from core import dcc_target as dt
        assert until(lambda: (dt.owner(self.port) or (0,))[0] == self.pid), "偽の受け口が聞き始めない"

    def lines(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def got(self, word="PROBE"):
        """届いた操作（この試験が送った印つきの物）。"""
        if "PROBE" not in word:      # 名前だけで探すと、一時フォルダの乱数の名前にも当たる
            word = "PROBE %s'" % word
        return [x for x in self.lines() if x.startswith("DATA") and word in x]

    def others(self):
        """版とシーン名の問い合わせ以外に届いた物。"""
        return [x for x in self.lines() if x.startswith("DATA") and "MFMID<" not in x]

    def close(self):
        subprocess.run(["taskkill", "/F", "/PID", str(self.pid)], capture_output=True, creationflags=0x08000000)
        self.proc.kill()
        self.proc.wait()
        from core import dcc_target as dt
        until(lambda: dt.owner(self.port) is None)


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    for p in kids:
        p.kill()
    finish(not fails)


def _step():
    from core import dcc_target as dt, maya_bridge as mb, standby as sb
    from core.compat import QMessageBox
    from ui import main_window_dcc as mwd
    from ui.dcc_pick import TargetDialog
    from ui.main_window import MainWindow
    d, P = tmpdir(), mb.PORT_RANGE
    offered, launched = [], []
    answer = [QMessageBox.No]
    QMessageBox.question = staticmethod(lambda _p, t, x, *a: (offered.append(x), answer[0])[1])
    QMessageBox.critical = staticmethod(lambda _p, t, x, *a: print("     エラーの窓:", x))
    sm.set(sb.KEY, False, save=False)

    def window():
        w = MainWindow(sm)
        w._maybe_offer_maya_bridge = lambda: None
        w._sm.set(w.STALE_CHECK_KEY, False, save=False)
        w._sm.set("dcc_raise_on_send", False, save=False)
        w._sm.set("dnd_action", "import", save=False)
        w.show()
        return w

    def send(w, name, opens=True):
        w._maya_send_or_prompt("'PROBE %s'" % name, name, log=None, opens=opens)

    def dlgs(w):
        app.processEvents()
        return [x for x in w.findChildren(TargetDialog) if x.isVisible()]

    def asked(w):
        until(lambda: dlgs(w), 6)
        return dlgs(w)

    def scan(w):
        until(lambda: not w._scan_running["maya"])
        QTest.qWait(100)
        w._refresh_maya_connections()
        until(lambda: not w._scan_running["maya"])
        QTest.qWait(200)

    # ── 1. 前回の番号に別の Maya がいる。一覧が出る前に開く ──
    a = Fake(P[2], "A_human.ma", d)
    sm.set("maya_command_port", P[2], save=False)
    sm.set(dt.KEY, [P[2], a.pid, 12345], save=False)              # pid が同じでも起動時刻が違う
    w = window()
    check(not w._bridge.is_connected(0.3), "前回の番号に別の Maya がいる: つながっていない扱い")
    send(w, "p1")
    box = asked(w)
    check(len(box) == 1 and "A_human.ma" in box[0].pick.currentText() and "2027" in box[0].pick.currentText(),
          "送る前に、版とシーン名を見せて聞く %r" % [b.pick.currentText() for b in box])
    check(not a.got() and not offered, "答えるまで何も届かない")
    box[0].cancel_btn.click()
    QTest.qWait(400)
    check(not a.got() and not dlgs(w), "やめたら届かない")
    scan(w)
    check(w._conn_combo.currentData() is None and w._conn_combo.findData(P[2]) > 0, "一覧には出るが、選ばれていない")
    check(not a.others(), "選んでいない Maya へは、版とシーン名の問い合わせ以外を送らない %r" % a.others()[:1])

    # 聞いている間に来た操作は、同じ答えで全部送る
    send(w, "p2")
    box = asked(w)
    send(w, "p3", opens=False)
    send(w, "p4", opens=False)
    check(len(dlgs(w)) == 1, "続けて操作しても、聞くのは 1 回")
    box[0].send_btn.click()
    check(until(lambda: len(a.got()) == 3), "選んだら 3 つとも届く %r" % a.got())
    send(w, "p5")
    check(until(lambda: len(a.got("p5")) == 1) and not dlgs(w), "一度選んだ Maya には、もう聞かずに送る")
    check(w._conn_combo.currentData() == P[2] and w._conn_combo.findData(None) < 0, "選んだ Maya が一覧で選ばれている")
    check(until(lambda: bool(a.others())), "選んだ Maya には保存の見張りなどを入れる")
    w.close()

    # ── 2. MFM を開き直す: 同じ Maya なら聞かない ──
    w = window()
    send(w, "p6")
    check(until(lambda: len(a.got("p6")) == 1) and not dlgs(w), "開き直しても、同じ Maya が動いていれば聞かずに送る")

    # ── 3. つないでいた Maya が閉じた。別の Maya がいる ──
    b = Fake(P[4], "B_other.ma", d)
    scan(w)
    check(w._conn_combo.currentData() == P[2], "別の Maya が増えても替わらない")
    a.close()
    scan(w)
    check(w._conn_combo.currentData() is None and w._bridge.who is None, "閉じても、別の Maya へ切り替えない")
    send(w, "p7")
    box = asked(w)
    check(len(box) == 1 and "B_other.ma" in box[0].pick.currentText() and not b.got(), "閉じた後に送る時は聞く")
    box[0].send_btn.click()
    check(until(lambda: len(b.got("p7")) == 1), "選んだ B へ届く")

    # ── 4. 同じ番号に別の Maya が来た（一覧はまだ B のまま）──
    b.close()
    c = Fake(P[4], "C_new.ma", d)
    send(w, "p8")
    box = asked(w)
    check(len(box) == 1 and "C_new.ma" in box[0].pick.currentText() and not c.got(), "同じ番号に来た別の Maya へは送らず聞く")
    c2 = c
    c2.close()                                                       # 聞いている間に閉じた
    c = Fake(P[4], "C_again.ma", d)
    box[0].send_btn.click()
    QTest.qWait(600)
    check(not c.got() and not c2.got(), "答える前に入れ替わっていたら送らない")

    # ── 5. 一覧で選ぶ ──
    e = Fake(P[6], "E_second.ma", d)
    scan(w)
    w._conn_combo.setCurrentIndex(w._conn_combo.findData(P[4]))
    send(w, "p9")
    check(until(lambda: len(c.got("p9")) == 1) and not dlgs(w) and not e.got(), "一覧で選んだ Maya へは聞かずに送る")

    # ── 6. ドラッグ: 落とした窓の Maya へ ──
    scene = os.path.join(d, "drop_PROBE.ma")
    with open(scene, "w", encoding="utf-8") as f:
        f.write('//Maya ASCII 2027 scene\nrequires maya "2027";\n')
    check(w._can_take_over_drop([scene], "maya", e.pid) == [scene], "落とした窓の Maya につながれば引き受ける")
    check(w._can_take_over_drop([scene], "maya", os.getpid()) == [], "連携の無い Maya への落下は、その Maya に任せる")
    n = len(c.got())
    w._on_maya_drop("import", [scene], "maya", e.pid)
    check(until(lambda: len(e.got("drop_PROBE")) == 1) and len(c.got()) == n and not dlgs(w),
          "ヘッダが C でも、落とした窓の E へ届く")
    check(w._bridge.port == P[6], "接続先の表示も、落とした Maya になる")
    n, m = len(c.got()), len(e.got())
    check(w._can_take_over_drop([scene], "maya", 0) == [scene], "窓が分からない時も引き受けて聞く")
    w._on_maya_drop("import", [scene], "maya", 0)
    box = asked(w)
    check(len(box) == 1 and box[0].pick.count() == 2 and (len(c.got()), len(e.got())) == (n, m), "窓が分からない時だけ聞く")
    box[0].pick.setCurrentIndex(box[0].pick.findData(P[4]))
    box[0].send_btn.click()
    check(until(lambda: len(c.got()) == n + 1) and len(e.got()) == m, "選んだ方へだけ届く")

    # 画面のドラッグの経路が、窓の pid を最後まで渡すこと
    import ui.browser_column_view as bcv
    cv = w._browser._column_view
    keep = bcv._cursor_over_dcc_window, bcv._cursor_window_pid, bcv.QApplication
    bcv._cursor_over_dcc_window, bcv._cursor_window_pid = lambda: "maya", lambda: e.pid
    bcv.QApplication = type("Q", (), {"widgetAt": staticmethod(lambda *_a: None)})
    m = len(e.got())
    try:
        mime = cv.make_drag_mime([scene])
        check(mime.urls() == [], "Maya へはファイルを渡さず、Manager が引き受ける")
        cv._notify_drag_finished([scene], mime)
    finally:
        bcv._cursor_over_dcc_window, bcv._cursor_window_pid, bcv.QApplication = keep
    check(until(lambda: len(e.got()) == m + 1) and len(c.got()) == n + 1, "ドラッグの経路でも、落とした窓の Maya へ 1 回届く")

    # ── 7. MFM から起動した Maya は聞かない。同じ頃に開いた別の Maya と間違えない ──
    c.close()
    e.close()
    scan(w)
    born = {}

    def launch(inst, command_port=None, **_k):
        launched.append(command_port)
        born["other"] = Fake(P[7], "H_human.ma", d)                  # 人が同じ頃に開いた
        born["mine"] = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=0x08000000)
        kids.append(born["mine"])
        return type("L", (), {"pid": born["mine"].pid, "poll": lambda self: None})()
    mwd.launch_maya = launch
    w._maya_launch_wrapper = lambda: ""
    from core.maya_version import MayaInstallation
    from pathlib import Path
    w._maya_inst = MayaInstallation(2027, Path("C:/x/bin/maya.exe"))
    answer[0] = QMessageBox.Yes
    send(w, "p10")
    check(len(launched) == 1 and len(offered) == 1, "1 本も動いていない時は、今までどおり起動を聞く")
    for _ in range(3):
        scan(w)
        QTest.qWait(800)
    check(not born["other"].got() and not born["other"].others() and w._bridge.port == launched[0],
          "起動を待つ間に、人が開いた別の Maya へは送らない・切り替えない")
    mine = Fake(launched[0], "untitled.ma", d)                        # 起動した Maya が番号を開いた（pid を読み替える）
    real = dt.who_of(mine.pid)
    w._pending_after_launch["to"] = real
    w._launch_claims["maya"]["pid"] = mine.pid
    check(until(lambda: len(mine.got("p10")) == 1, 12) and not born["other"].got() and not dlgs(w),
          "起動した Maya へは聞かずに、続きを送る")
    scan(w)
    send(w, "p11")
    check(until(lambda: len(mine.got("p11")) == 1) and not dlgs(w), "起動した Maya は選んだ物として扱う")
    w.close()

    # ── 8. Blender も同じ ──
    from core import blender_bridge as bl
    B = bl.PORT_RANGE
    a = Fake(B[1], "A_human.blend", d)
    sm.set("blender_command_port", B[1], save=False)
    w = window()

    def bscan():
        until(lambda: not w._scan_running["blender"])
        QTest.qWait(100)
        w._refresh_blender_connections()
        until(lambda: not w._scan_running["blender"])
        QTest.qWait(200)

    def bsend(name, opens=True):
        w._blender_send_or_prompt("'PROBE %s'" % name, name, log=None, opens=opens)
    combo = w._bl_conn_combo
    bsend("b1")
    box = asked(w)
    check(len(box) == 1 and "Blender" in box[0].windowTitle() and "A_human.blend" in box[0].pick.currentText()
          and not a.got() and mine.got("b1") == [], "Blender: 前回の番号に別の Blender がいたら、送る前に聞く")
    box[0].cancel_btn.click()
    bscan()
    check(combo.currentData() is None and not a.others(), "Blender: 一覧の後も選ばれず、問い合わせ以外は届かない")
    bsend("b2")
    asked(w)[0].send_btn.click()
    check(until(lambda: len(a.got("b2")) == 1), "Blender: 選んだら届く")
    bsend("b3")
    check(until(lambda: len(a.got("b3")) == 1) and not dlgs(w), "Blender: 一度選べば聞かない")
    w.close()
    w = window()
    combo = w._bl_conn_combo
    bsend("b4")
    check(until(lambda: len(a.got("b4")) == 1) and not dlgs(w), "Blender: 開き直しても同じ相手なら聞かない")
    b = Fake(B[3], "B_other.blend", d)
    bscan()
    check(combo.currentData() == B[1], "Blender: 別の Blender が増えても替わらない")
    a.close()
    bscan()
    check(combo.currentData() is None and not b.got(), "Blender: 閉じても、別の Blender へ切り替えない")
    c = Fake(B[1], "C_same_port.blend", d)
    bsend("b5")
    box = asked(w)
    check(box[0].pick.count() == 2 and not b.got() and not c.got(), "Blender: 同じ番号に来た別の Blender へも、聞くまで送らない")
    box[0].cancel_btn.click()
    bscan()
    combo.setCurrentIndex(combo.findData(B[1]))
    blend = os.path.join(d, "drop_PROBE.blend")
    open(blend, "wb").close()
    check(w._can_take_over_drop([blend], "blender", b.pid) == [blend], "Blender: 落とした窓につながれば引き受ける")
    w._on_maya_drop("import", [blend], "blender", b.pid)
    check(until(lambda: len(b.got("drop_PROBE")) == 1) and not c.got() and not dlgs(w),
          "Blender: ヘッダが C でも、落とした窓の B へ届く")
    b.close()
    c.close()
    bscan()

    def launch_bl(inst, command_port=None, **_k):
        launched.append(command_port)
        born["bl_other"] = Fake(B[5], "H_human.blend", d)
        born["bl"] = Fake(command_port, "untitled.blend", d)
        return type("L", (), {"pid": born["bl"].pid, "poll": lambda self: None})()
    mwd.launch_blender = launch_bl
    w._blender_inst = type("I", (), {"version": "5.2", "executable": "C:/x/blender.exe", "is_available": True})()
    n = len(offered)
    bsend("b6")
    check(len(offered) == n + 1 and "Blender 5.2" in offered[-1], "Blender: 動いていない時は、今までどおり起動を聞く")
    check(until(lambda: len(born["bl"].got("b6")) == 1, 12) and not born["bl_other"].got() and not dlgs(w),
          "Blender: 起動した方へだけ、聞かずに続きを送る")
    w.close()


run(step, timeout=165000)
