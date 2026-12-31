# -*- coding: utf-8 -*-
"""裏のスレッドは、仕事が無くなれば終わり、必要になればまた動く（2026-12-26）。

Maya の中で入れ直すたびに、前の版のスレッドが終わらずに 10 本ずつ増えていた。
止まり具合の見張りは、窓が無くなった後も «固まった» と誤って記録し続け、メインスレッドの
途中の値（＝ Qt の部品）を次の記録まで持ち続けていた。"""
import os
import threading
import time

from _common import QTest, finish, flush_deleted, run, sm, tmpdir

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def alive(*names):
    return sorted(t.name for t in threading.enumerate() if t.name.startswith(names))


def wait_until(fn, sec=6.0):
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        QTest.qWait(50)
        time.sleep(0.05)      # pip 版の qWait は待つ間もほかのスレッドを動かさない
    return fn()


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    from core import display_names, fast_stat, integrations
    from core.integrations import manager as im
    from ui import freeze_watchdog as fw
    from ui.browser_util import _SafeIconProvider
    from ui.main_window import MainWindow
    for m in (display_names, fast_stat, im):
        m.IDLE_SEC = 0.3
    _SafeIconProvider.IDLE_SEC = 0.3

    names = ("mfm-display", "mfm-fast-stat", "mfm-integrations", "mfm-icon-isdir")
    here = tmpdir()
    mgr = integrations.get_manager()
    prov = _SafeIconProvider()

    def use():
        display_names.load(here)
        fast_stat.kind(os.path.join(here, "x%s" % time.monotonic()))
        mgr.start(True)
        mgr.request_status(here, force=True)
        prov._isdir_nowait(os.path.join(here, "y%s" % time.monotonic()), False)

    use()
    check(len({n.split("-")[1] for n in alive(*names)}) == 4, "使えば動く %r" % alive(*names))
    check(wait_until(lambda: not alive(*names), 40), "仕事が無くなれば終わる %r" % alive(*names))
    got = []
    mgr.status_updated.connect(got.append)
    use()
    p = os.path.join(here, "folder.v1")
    os.makedirs(p, exist_ok=True)
    check(fast_stat.kind(p, wait=2.0) == "dir", "また使えば答えが返る（種類）")
    check(wait_until(lambda: got), "また使えば答えが返る（連携の状態）")
    prov._isdir_nowait(p, True)
    check(wait_until(lambda: prov._isdir_nowait(p, True)), "また使えば答えが返る（フォルダかどうか）")

    # 見張りは窓がある間だけ
    w = MainWindow(sm)
    w.show()
    QTest.qWait(300)
    if not alive("mfm-freeze"):
        fw.install(w)
    check(len(alive("mfm-freeze")) == 1, "窓がある間は見張る")

    # Maya が答えた設定フォルダは、裏のスレッドの Qt タイマーではなく合図で画面側へ届く
    from ui import main_window_dcc as mwd
    asked = []
    w._bridge_notify.app_dir.disconnect()
    w._bridge_notify.app_dir.connect(lambda d: asked.append((d, threading.current_thread() is threading.main_thread())))
    keep = mwd.scan_ports, mwd.MayaBridge.send_python
    mwd.scan_ports = lambda *a, **k: ([20261], [])
    mwd.MayaBridge.send_python = lambda *_a, **_k: (True, "x")
    p_id, p_ad = mwd.parse_identify, None
    mwd.parse_identify = lambda _r: ("2024", "", 1)
    from core import maya_bridge as mb
    p_ad, mb.parse_app_dir = mb.parse_app_dir, lambda _r: "C:/somewhere/maya"
    from core import dcc_target as dt
    dt.owner = lambda _p: (1, 1)
    dt.CHOSEN.add((1, 1))                    # 聞くのは選んだ Maya にだけ
    w._scan_running["maya"] = False
    w._refresh_maya_connections()
    check(wait_until(lambda: asked) and asked[0] == ("C:/somewhere/maya", True), "設定フォルダの照合は画面側で動く %r" % asked)
    mwd.scan_ports, mwd.MayaBridge.send_python = keep
    mwd.parse_identify, mb.parse_app_dir = p_id, p_ad

    w2 = MainWindow(sm)
    fw.install(w2)
    check(len(alive("mfm-freeze")) == 1, "窓が増えても見張りは 1 つ")
    w2.close()
    w2.deleteLater()
    flush_deleted()
    QTest.qWait(1300)
    check(len(alive("mfm-freeze")) == 1, "片方を閉じても見張りは続く")
    w.close()
    w.deleteLater()
    flush_deleted()
    check(wait_until(lambda: not alive("mfm-freeze")), "窓が無くなれば見張りも終わる")


run(step, timeout=120000)
