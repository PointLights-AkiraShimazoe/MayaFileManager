# -*- coding: utf-8 -*-
"""ディスクや裏起動の部品が返事をしなくても、画面のスレッドは待たない（2027-01-01）。

実機 2027-01-01 22:17: PC のディスクへの書き込みが止まり、コンパクトの記録を 1 行書く所で MFM の窓が固まった。
ここでは «返らないディスク» を作り、画面のスレッドから呼ぶ口がすぐ戻る事と、返った後に何も失われない事を見る。"""
import ast
import glob
import json
import os
import threading
import time

from _common import ROOT, app, finish
import _common

from core import fast_stat as fs
from core import log_lines, side_lane
from core import settings_manager as smod
from core import standby as sb

TMP = _common._mk_tmp("mfm_waits_")


fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def took(fn):
    t = time.monotonic()
    r = fn()
    return time.monotonic() - t, r


def until(fn, sec=10.0):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return bool(fn())


def test_logs():
    from ui.browser_util import _MFM_LOG_DIR, fileops_log
    from ui.compact_mode import _compact_log
    from ui.fs_churn_guard import fswatch_log
    from core.maya_bridge import bridge_log
    from core.maya_version import launch_log
    gate = threading.Event()
    log_lines._lane.run(gate.wait)                 # 書き込みが返らない
    try:
        sec, _ = took(lambda: [f("止まっている間 %d" % i) for i in range(50)
                               for f in (_compact_log, fileops_log, fswatch_log, bridge_log, launch_log)])
        check(sec < 0.5, "記録が書けない間に 250 行: %.2f 秒で戻る" % sec)
    finally:
        gate.set()
    check(log_lines._lane.flush(10), "返った後に、残りを書き終える")
    text = open(os.path.join(_MFM_LOG_DIR, "mfm_compact.log"), encoding="utf-8").read()
    got = [ln.rsplit(" ", 1)[1] for ln in text.splitlines() if "止まっている間" in ln]
    check(got == [str(i) for i in range(50)], "止まっている間の行が、順番どおりに全部残る")
    _compact_log("普段の 1 行")
    check("普段の 1 行" in open(os.path.join(_MFM_LOG_DIR, "mfm_compact.log"), encoding="utf-8").read(),
          "普段は、戻った時には書き終わっている")


def test_settings():
    sm, other = smod.SettingsManager(), smod.SettingsManager()
    path = sm._settings_path()
    disk = lambda: json.load(open(str(path), encoding="utf-8"))
    sm.set("t_a", 1)
    check(disk()["t_a"] == 1, "普段は、戻った時には保存されている")
    other.set("t_other", "相手")
    sm.set("t_a", 2)
    check(disk()["t_other"] == "相手" and sm.get("t_other") == "相手", "別のマネージャーの変更を消さず、取り込む")

    gate, real = threading.Event(), smod.SettingsManager._save_json
    smod.SettingsManager._save_json = staticmethod(lambda p, d: (gate.wait(), real(p, d))[1])
    try:
        sec, _ = took(lambda: [sm.set("t_a", i) for i in range(100, 200)])
        check(sec < smod.SAVE_WAIT_SEC + 0.7, "保存が返らない間に 100 回変更: %.2f 秒で戻る" % sec)
        check(sm.get("t_a") == 199, "画面の側は、今の値のまま")
    finally:
        gate.set()
        check(sm.flush(10), "返った後に、残りを書き終える")
        smod.SettingsManager._save_json = staticmethod(real)
    check(disk()["t_a"] == 199, "最後の値が保存される")
    other.set("t_other", "相手 2")
    sm.set("t_b", 1)
    check(disk()["t_other"] == "相手 2" and disk()["t_a"] == 199 and sm.get("t_other") == "相手 2",
          "止まった後も、別のマネージャーの変更を消さない")

    smod.SettingsManager._save_json = staticmethod(lambda p, d: False)
    sm.set("t_c", 5)
    smod.SettingsManager._save_json = staticmethod(real)
    sm.set("t_b", 2)
    check(disk().get("t_c") == 5, "書けなかった変更は、次の保存で書く")


def test_stat():
    gate, real_stat, real_isdir = threading.Event(), os.stat, os.path.isdir
    dead = os.path.join(TMP, "dead")
    os.makedirs(os.path.join(TMP, "alive"), exist_ok=True)

    def slow(real):
        def f(p, *a, **k):
            if isinstance(p, str) and p.startswith(dead):
                gate.wait()
            return real(p, *a, **k)
        return f
    os.stat, os.path.isdir = slow(real_stat), slow(real_isdir)
    real_drive, fs._drive = fs._drive, lambda p: "d:" if p.startswith(dead) else "c:"
    try:
        sec, _ = took(lambda: fs.real_dir(os.path.join(dead, "0"), 1.0))
        check(sec < 1.3, "返らないドライブ: 1 回目は %.2f 秒で戻る" % sec)
        time.sleep(0.2)
        sec, _ = took(lambda: [fs.real_dir(os.path.join(dead, str(i)), 1.0) for i in range(1, 40)])
        check(sec < 0.5, "2 回目からは待たない（39 回で %.2f 秒）" % sec)
        # 止まった問い合わせがスレッドを使い切っても、ほかの場所へは答えられる
        check(until(lambda: fs.kind(os.path.join(TMP, "alive"), 0.0) == "dir", 5), "ほかの場所の答えは返る")
    finally:
        gate.set()
        os.stat, os.path.isdir, fs._drive = real_stat, real_isdir, real_drive
    link = os.path.join(TMP, "link")
    try:
        os.symlink(os.path.join(TMP, "alive"), link, target_is_directory=True)
    except (OSError, NotImplementedError):
        return
    until(lambda: not fs._inflight)
    check(fs.real_dir(link, 2.0) and fs.is_link(link, 2.0) and not fs.is_link(TMP, 2.0),
          "リンクは、たどれば フォルダ、見分ければ リンク")


def test_flat():
    from ui import flat_column as fc
    d = os.path.join(TMP, "flat")
    os.makedirs(d, exist_ok=True)
    for n in ("a.ma", "b.ma"):
        open(os.path.join(d, n), "w").close()
    w = fc.FlatColumn()
    w.set_sources([d])
    check(len(w.all_paths()) == 2, "平坦表示: 普段はすぐ並ぶ")
    gate, real = threading.Event(), fc._gather
    fc._gather = lambda *a: (gate.wait(), real(*a))[1]
    try:
        sec, _ = took(lambda: w.set_sources([d]))
        check(sec < fc.GATHER_WAIT_SEC + 0.5 and not w.all_paths(), "一覧が返らない時は、待つのをやめる（%.1f 秒）" % sec)
        sec, _ = took(lambda: w.set_sources([d]))
        check(sec < 0.3, "続けて選んでも、もう待たない（%.2f 秒）" % sec)
    finally:
        gate.set()
        fc._gather = real
    check(until(lambda: (app.processEvents(), len(w.all_paths()) == 2)[1]), "届いたら並ぶ（2 重にならない）")
    w.deleteLater()


def test_standby():
    class Host:
        lock = threading.Lock()
        n = 0

        def state(self):
            with self.lock:
                self.n += 1
                return {"state": "ready", "pid": 7}
    h = Host()
    check(sb.state(h)["state"] == "ready" and not sb.stuck(), "裏起動: 普段は今の状態が返る")
    h.lock.acquire()                               # 部品が、止まった窓の返事を待っている
    try:
        sec, got = took(lambda: [sb.state(h) for _ in range(200)])
        check(sec < 0.6, "部品が返事をしない間に 200 回: %.2f 秒で戻る" % sec)
        check(got[-1]["state"] == "ready" and sb.stuck(), "最後に分かっていた状態を見せ、返事が無い事も分かる")
        check(sb.LANE.waiting() < 3, "聞くだけの頼みを溜めない")
    finally:
        h.lock.release()
    check(until(lambda: not sb.stuck()) and sb.state(h)["pid"] == 7, "返事が戻れば、元どおり")


def test_lane():
    lane = side_lane.Lane("t", limit=3)
    try:
        lane.run(lambda: 1 / 0, 2.0)
        check(False, "例外が上がる")
    except ZeroDivisionError:
        check(True, "待っている間の例外は、頼んだ側へ上がる")
    check(lane.run(lambda: 5, 2.0) == (True, 5), "例外の後も動く")


def test_source():
    """画面側のコードが、記録をファイルへ直接足さない。"""
    bad = []
    for f in glob.glob(os.path.join(ROOT, "ui", "*.py")):
        if os.path.basename(f) == "freeze_watchdog.py":      # 見張りのスレッドだけが書く
            continue
        for n in ast.walk(ast.parse(open(f, encoding="utf-8").read())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open" and len(n.args) > 1 \
                    and isinstance(n.args[1], ast.Constant) and "a" in str(n.args[1].value):
                bad.append("%s:%d" % (os.path.basename(f), n.lineno))
    check(not bad, "ui/ に、直接の追記が無い %s" % bad)


for t in (test_lane, test_logs, test_settings, test_stat, test_flat, test_standby, test_source):
    t()
finish(not fails)
