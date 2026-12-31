# -*- coding: utf-8 -*-
"""まだ一度も使っていない版の Maya は裏で起動せず、使って閉じたら自動で用意する。開いた時は前回の版に戻す。

使っていない版の Maya は、起動の途中で最初の質問の窓を出して止まる。裏では誰も答えられない。
"""
import time
from pathlib import Path

from _common import QTest, finish, run, sm, tmpdir
from _standby_world import World, used_before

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
    from ui import main_window
    base = tmpdir()
    world = World(base)
    real = plsstandby.Host
    plsstandby.Host = lambda log=None: real(base=base, win=world, log=log)
    ran = []

    def launch_maya(inst, env_extra=None, creationflags=0, hidden=False, **_k):
        ran.append(str(inst.version))
        return type("P", (), {"pid": world.launch(env_extra, creationflags, hidden), "poll": lambda self: None})()
    mv.launch_maya = launch_maya
    sb.shown_windows = world.windows
    inst = [mv.MayaInstallation(v, Path("C:/x/%s/bin/maya.exe" % v)) for v in ("2024", "2026", "2027")]
    main_window.find_installed_maya_versions = lambda *a, **k: list(inst)
    sb.update_bridge("2024")

    def window():
        w = main_window.MainWindow(sm)
        w._maybe_offer_maya_bridge = lambda: None
        w._refresh_connections = w._refresh_maya_connections = lambda *a: None
        w._bridge_notify.installs.disconnect()
        return w

    # 開いた時の版
    chosen = lambda w: (str(w._maya_inst.version), str(w._maya_combo.currentData().version))
    sm.set("last_maya_version", "", save=False)
    w = window()
    check(chosen(w) == ("2027", "2027"), "覚えが無ければ一番新しい版 %r" % (chosen(w),))
    w._maya_combo.setCurrentIndex(w._maya_combo.count() - 1)
    check(chosen(w) == ("2024", "2024") and sm.get("last_maya_version") == "2024", "2024 を選ぶ")
    w.deleteLater()
    sm.set("last_maya_version", "2019", save=False)
    w = window()
    check(chosen(w) == ("2027", "2027"), "覚えた版がもう無ければ一番新しい版")
    w.deleteLater()
    sm.set("last_maya_version", "2024", save=False)
    w = window()
    check(chosen(w) == ("2024", "2024"), "開き直すと、前回選んでいた版 %r" % (chosen(w),))
    w.resize(1600, 800)
    w.show()

    # まだ使っていない版
    ctl = w._standby
    check(ctl.set_enabled(True) and ctl.on(), "オンのまま受け付ける")
    QTest.qWait(1500)
    check(not ran and ctl.problem == "first" and ctl.now["view"] == "cannot", "使っていない版は裏で起動しない")
    check("一度起動して閉じる" in ctl.now["tip"][1], "どうすればよいかを、マウスを乗せた時に言う %r" % ctl.now["tip"])
    check(not ctl.usable() and not ctl.open(), "起動と «開く» は普通の起動に任せる")
    used_before("2024")
    check(until(lambda: ctl.now["view"] == "ready", 15) and ran == ["2024"], "使って閉じると、何も押さなくても用意する %r" % ran)

    # 別の使っていない版へ替えると、待っていた物は消える。使った版へ戻すと用意する
    row = {str(w._maya_combo.itemData(i).version): i for i in range(w._maya_combo.count())}
    w._maya_combo.setCurrentIndex(row["2026"])
    check(until(lambda: not world.hidden(), 5) and ctl.now["view"] == "cannot", "使っていない版へ替えると、前の版は消える")
    w._maya_combo.setCurrentIndex(row["2024"])
    check(until(lambda: ctl.now["view"] == "ready", 15) and set(ran) == {"2024"}, "使った版へ戻すと、また用意する %r" % ran)


run(step)
