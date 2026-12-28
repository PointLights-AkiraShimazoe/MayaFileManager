# -*- coding: utf-8 -*-
"""裏起動は、どの止まり方からも自分で戻る（2026-12-28）。表は docs/裏起動_状態の表.md。

本物の部品（plsstandby.Host）と偽の Maya で、止まり方 × 出来事 の全部を確かめる。待つ秒数だけを短くしてある。
"""
import json
import os
import threading
import time

from _common import finish, tmpdir
from _standby_world import World
import plsstandby
from plsstandby import host as hm

fails = []
hm.SETTLE = hm.REFILL = 0.05
hm.CHECK, hm.GONE, hm.STUCK = 0.1, 0.1, 5.0
hm.POKE_GAP, hm.NO_AGENT = 0.2, 0.2
SHORT = {"BACKOFF": (0.1, 0.15, 0.2, 0.25, 0.3), "RECHECK": (0.6, 0.6, 0.6), "NO_AGENT_WAIT": 0.6}
LONG = {"BACKOFF": (600.0,) * 5, "RECHECK": (600.0,) * 3, "NO_AGENT_WAIT": 600.0}


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


class Sick(World):
    """準備の途中で止まる Maya。sick が空になれば、次からは普段どおり。"""
    sick = ""

    def launch(self, env, flags, hidden):
        if self.sick == "起動できない":
            raise OSError("起動できない")
        return super().launch(env, flags, hidden)

    def _maya(self, pid, d):
        if self.sick == "準備中に落ちる":
            time.sleep(0.02)
            d["alive"] = False
        elif self.sick == "連携が動かない":
            while d["alive"]:
                time.sleep(0.01)
        else:
            if self.sick == "窓の返事待ち":
                self._w(d, "blocked", {"windows": ["ようこそ"]})
                threading.Thread(target=self._answer, args=(d,), daemon=True).start()
                self.hold_prep = True
            super()._maya(pid, d)

    def _answer(self, d):
        while d["alive"] and not d["shown"]:          # 前に出たら、人が窓に答える
            time.sleep(0.01)
        self.hold_prep = False

    def commit_mb(self):
        return (3000, 200000) if self.sick == "メモリ不足" else self.commit


def until(fn, sec=6.0):
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        time.sleep(0.005)
    return bool(fn())


def spec(world, v="2027"):
    return {"key": {"v": v}, "version": v, "bin": "", "launch": lambda e, c, h: type("P", (), {"pid": world.launch(e, c, h)})()}


STUCK = {"起動できない": ("paused", "failed"), "準備中に落ちる": ("paused", "failed"), "連携が動かない": ("failed",),
         "窓の返事待ち": ("blocked",), "メモリ不足": ("paused",), "ビルドの間": ("paused",), "ほかの MFM が受け持ち": ("paused",)}


def one(sick, event):
    w = Sick(tmpdir())
    fast = event == "時間がたつ"
    for k, v in (SHORT if fast else LONG).items():
        setattr(hm, k, v)
    person = w.normal()
    hold = os.path.join(w.base, "hold.json")
    w.sick = sick
    if sick == "ビルドの間":
        with open(hold, "w") as f:
            json.dump({"until": time.time() + 600}, f)
    if sick == "ほかの MFM が受け持ち":
        w.mutexes.add("Local\\plsstandby.host")
    h = plsstandby.Host(base=w.base, win=w, tick=0.02)
    try:
        h.start(spec(w))
        if not until(lambda: h.state()["state"] in STUCK[sick] and h.state()["reason"] != ""  or h.state()["state"] == "blocked"):
            return "止まらない %r" % h.state()
        time.sleep(0.25)
        # 原因が無くなった後、出来事が 1 つだけ起きる
        w.sick, w.hold_prep = "", False if sick != "窓の返事待ち" else w.hold_prep
        w.mutexes.discard("Local\\plsstandby.host") if sick.startswith("ほか") else None
        if os.path.isfile(hold):
            os.remove(hold)
        if event == "人の Maya が閉じる":
            w.procs[person]["alive"] = False
        elif event == "起動か «開く» を押す":
            r = h.open({"v": "2027"}, port=1)
            if sick == "窓の返事待ち" and (r["result"] != "adopted" or not until(lambda: h.ticket(r["ticket"])["status"] == "opened")):
                return "返事待ちの Maya を表に出せない %r" % r
            if sick != "窓の返事待ち" and r["result"] not in ("unavailable", "adopted", "handed"):
                return "%r" % r
            hm.REFILL_MAX = 0.2
        elif event == "版を切り替える":
            h.start(spec(w, "2024"))
        elif event == "オフにしてオンにする":
            h.stop()
            h.start(spec(w))
        w.hold_prep = w.hold_prep and h.state()["state"] == "blocked"
        ok = until(lambda: (setattr(w, "hold_prep", False) if h.state()["state"] != "blocked" else None) or h.state()["state"] == "ready")
        return "" if ok and len(w.hidden()) == 1 and w.max_hidden == 1 else "戻らない %r 裏 %d" % (h.state(), len(w.hidden()))
    finally:
        h.close(0.3)


hm.REFILL_MAX = 0.2
for sick in STUCK:
    for event in ("時間がたつ", "人の Maya が閉じる", "起動か «開く» を押す", "版を切り替える", "オフにしてオンにする"):
        if sick == "連携が動かない" and event in ("人の Maya が閉じる", "起動か «開く» を押す"):
            continue          # 連携を直す（start し直す）か、時間がたつまでは、試しても同じ
        t = time.monotonic()
        bad = one(sick, event)
        check(not bad, "%s → %s: 準備完了に戻る（%.1f 秒）%s" % (sick, event, time.monotonic() - t, bad))
finish(not fails)
