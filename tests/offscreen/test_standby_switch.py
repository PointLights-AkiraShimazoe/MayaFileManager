# -*- coding: utf-8 -*-
"""起動する Maya の版を替えたら、ほかに何も触らなくても、すぐ替えた版の用意を始める（2026-12-28）。

本物の部品（plsstandby.Host、待つ秒数もそのまま）と偽の Maya を使う。画面の操作は版の切り替えだけ。
"""
import time
from pathlib import Path

from _common import QTest, finish, run, sm, tmpdir
from _standby_world import World

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def until(fn, sec):
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        QTest.qWait(10)
    return bool(fn())


class Slow(World):
    """起動してから deaf_sec の間は、終わる合図を聞けない Maya。"""
    deaf_sec = 0.0

    def _maya(self, pid, d):
        end = time.time() + self.deaf_sec
        while time.time() < end and d["alive"]:
            time.sleep(0.01)
        if d["alive"]:
            super()._maya(pid, d)


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    from core import standby
    standby.close()
    finish(not fails)


def _step():
    import plsstandby
    from core import maya_version as mv, standby as sb
    from ui import tray
    from ui.main_window import MainWindow
    base = tmpdir()
    world = Slow(base)
    real = plsstandby.Host
    plsstandby.Host = lambda log=None: real(base=base, win=world, log=log)
    ran = []                                        # (版, 時刻)

    def launch_maya(inst, env_extra=None, creationflags=0, hidden=False, **_k):
        ran.append((str(inst.version), time.monotonic()))
        return type("P", (), {"pid": world.launch(env_extra, creationflags, hidden), "poll": lambda self: None})()
    mv.launch_maya = launch_maya
    sb.bridge_problem = lambda *a, **k: ""
    sb.shown_windows = world.windows
    w = MainWindow(sm)
    w._maybe_offer_maya_bridge = lambda: None
    scans = []
    w._refresh_connections = w._refresh_maya_connections = lambda *a: scans.append(1)
    w._bridge_notify.installs.disconnect()   # この PC に入っている Maya で、途中で置き替えない
    inst = [mv.MayaInstallation(v, Path("C:/x/%s/bin/maya.exe" % v)) for v in (2024, 2027)]
    w._maya_installs, w._maya_inst = inst, inst[1]
    w._populate_version_combos()
    w.resize(1600, 800)
    w.show()
    ctl, combo = w._standby, w._maya_combo
    row = {combo.itemData(i).version: i for i in range(combo.count())}
    ready = lambda: ctl.now is not None and ctl.now["view"] == "ready"
    ctl.set_enabled(True)
    check(until(ready, 8) and ran[-1][0] == "2027", "始めは 2027 が準備完了")

    def switch(ver, name):
        n, t = len(ran), time.monotonic()
        combo.setCurrentIndex(row[ver])
        now = ctl.now
        check(now["view"] == "preparing" and now["texts"][0] == "準備中 0秒" and "Maya %s" % ver in now["tip"][0],
              "%s: 替えた瞬間に «準備中»、替えた版の名前 %r" % (name, now["tip"][:1]))
        ok = until(lambda: len(ran) > n, 6)
        took = ran[-1][1] - t if ok else 99
        check(ok and ran[-1][0] == str(ver) and took < 1.5, "%s: 何も触らずに %s の用意が始まる（%.2f 秒）" % (name, ver, took))
        check(until(ready, 8) and len(world.hidden()) == 1, "%s: 準備完了まで進む。裏は 1 つだけ" % name)

    # 前面でも、フォーカスを失っていても、しまっていても同じ
    switch(2024, "使用中の Maya なし")
    w.clearFocus()
    w.lower()
    switch(2027, "ほかのアプリが前")
    other = world.normal()                          # MFM と関係の無い Maya
    switch(2024, "関係の無い Maya がある")
    used = world.normal()
    sb.host().track(used)
    switch(2027, "使用中の Maya がある")
    world.procs[used]["alive"] = False              # 使っていた Maya を閉じる
    n = len(ran)
    QTest.qWait(1500)
    check(ready() and len(ran) == n, "使用中の Maya を閉じても、準備完了のまま")
    switch(2024, "使用中の Maya を閉じた後")
    w.showMinimized()
    switch(2027, "最小化")
    w.showNormal()
    c = w._compact()
    c.set_active(True)
    switch(2024, "コンパクト")
    c.set_active(False)
    QTest.qWait(50)
    w.close()
    check(w._tray.away or not w.isVisible(), "× で通知領域へ")
    switch(2027, "通知領域")

    # 続けて替えた時は、最後の物だけ。元へ戻した時は、待っていた物をそのまま使う
    from core import win_front
    win_front.bring(w)
    # 版の一覧を開いたまま
    combo.showPopup()
    switch(2024, "一覧を開いたまま")
    combo.hidePopup()
    switch(2027, "一覧を閉じた後")

    n, pid = len(ran), world.hidden()[0]
    combo.setCurrentIndex(row[2024])
    QTest.qWait(50)
    check(ctl.now["view"] == "preparing", "替えた直後は準備中")
    combo.setCurrentIndex(row[2027])
    check(ready(), "すぐ元の版へ戻すと、すぐ準備完了に戻る")
    QTest.qWait(3500)
    check(len(ran) == n and world.hidden() == [pid], "作り直さない")
    for v in (2024, 2027, 2024, 2027, 2024):
        combo.setCurrentIndex(row[v])
        QTest.qWait(30)
    check(until(lambda: len(ran) > n and ready(), 6), "続けて替えても、最後の版が準備完了になる")
    QTest.qWait(1000)
    check([r[0] for r in ran[n:]] == ["2024"] and len(world.hidden()) == 1, "続けて替えた途中の版は起動しない %r" % ran[n:])

    # 準備の途中で替える。替えてすぐオフにする
    world.prep = 1.0
    combo.setCurrentIndex(row[2027])
    until(lambda: ran[-1][0] == "2027", 3)
    switch(2024, "準備の途中")
    # 起動しかけの Maya は、終わる合図をまだ聞けない。替え続けても、残らず、増えない
    world.deaf_sec, world.prep = 1.5, 0.1
    n = len(ran)
    for i in range(6):
        combo.setCurrentIndex(row[2027 if i % 2 == 0 else 2024])
        QTest.qWait(500)
    t = time.monotonic()
    combo.setCurrentIndex(row[2027])
    check(ctl.now["view"] == "preparing", "起動しかけで替えても、すぐ «準備中»")
    check(until(lambda: ready() and ran[-1][0] == "2027", 10), "替え続けた後も、最後の版が準備完了になる（%.1f 秒）" % (time.monotonic() - t))
    QTest.qWait(3500)
    check(len(world.hidden()) == 1 and world.max_hidden == 1, "起動しかけの物が残らない・増えない（起動 %d 回、同時に最大 %d）"
          % (len(ran) - n, world.max_hidden))
    world.deaf_sec = 0.0
    check(not scans[1:], "欄の更新は、起動の時の 1 回だけ（%d）" % len(scans))
    n = len(ran)
    combo.setCurrentIndex(row[2024])
    ctl.set_enabled(False)
    QTest.qWait(1500)
    check(len(ran) == n and not world.hidden(), "替えてすぐオフにしたら、始めない")
    # 替えてすぐ開く: 前の版の Maya は使わない。用意が始まった後なら、替えた版の Maya が続きから使われる
    combo.setCurrentIndex(row[2027])
    ctl.set_enabled(True)
    check(until(lambda: ready() and ran[-1][0] == "2027", 8), "オンにし直すと、選んである版を用意する")
    pid = world.hidden()[0]
    combo.setCurrentIndex(row[2024])
    check(not ctl.open() and not world.procs[pid]["shown"], "替えた直後に開いても、前の版の Maya は渡さない")
    check(until(lambda: ran[-1][0] == "2024", 3), "替えた版の用意が始まる")
    until(lambda: ctl.now["view"] == "preparing" and sb.host().state()["pid"] == world.launched[-1], 2)
    pid = world.launched[-1]
    check(ctl.open() and until(lambda: world.procs[pid]["shown"], 5), "用意の途中で開くと、替えた版の Maya が前に出る")
    combo.setCurrentIndex(row[2027])
    QTest.qWait(1500)
    check(world.procs[pid]["alive"], "渡した Maya は、その後に版を替えても閉じない")
    check(world.alive(other, world.procs[other]["born"]) and other not in world.killed, "関係の無い Maya には触らない")
    check(world.max_hidden == 1, "裏の Maya は、いつも 1 つまで（%d）" % world.max_hidden)
    ctl.set_enabled(False)


if __name__ == "__main__":
    run(step, timeout=150000)
