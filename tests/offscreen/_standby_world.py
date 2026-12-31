# -*- coding: utf-8 -*-
"""裏起動の試験用: 偽の Windows と偽の Maya（部品 plsFastStart/tests/fakewin.py を元にした）。

Maya も本物のプロセスも使わない。依頼の python は実際に実行し、OPENED に残す。"""
import json
import os
import threading
import time

OPENED = []                 # (pid, 名前)
_here = threading.local()


def opened(name):
    """依頼のコードから呼ばれる «シーンを開いた»。"""
    w, pid = _here.at
    OPENED.append((pid, name))
    if name in w.crash_on:
        raise SystemExit
    if name in w.error_on:
        raise RuntimeError("壊れたファイル")
    return "opened:" + name


def used_before(*versions):
    """試験用の設定フォルダに、その版の Maya を一度使った跡（設定）を作る。"""
    from core import maya_bridge as mb
    for v in versions:
        d = os.path.join(mb.maya_app_dir(), str(v), "prefs")
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "userPrefs.mel"), "w").close()


class World:
    def __init__(self, base):
        self.base, self.procs, self.events, self.mutexes, self.n = base, {}, {}, set(), 1000
        self.commit, self.launched, self.flags = (90000, 200000), [], []
        self.prep, self.hold_prep, self.deaf, self.slow_open = 0.1, False, False, 0.0
        self.crash_on, self.error_on, self.killed = set(), set(), []
        self.procs[os.getpid()] = {"born": 1.0, "alive": True}
        self.max_hidden = 0
        self.run_code = True        # False = 本物の maya.cmds を呼ぶコードなので実行しない

    def created(self, pid):
        p = self.procs.get(pid)
        return p["born"] if p else None

    def alive(self, pid, born):
        p = self.procs.get(pid)
        return bool(p and p["alive"] and p["born"] == born)

    def kill(self, pid, born):
        if not self.alive(pid, born):
            return False
        assert not self.procs[pid].get("shown"), "使用中の Maya を閉じた"
        self.procs[pid]["alive"] = False
        self.killed.append(pid)
        return True

    def leftovers(self, pid, born, d): return []
    def load(self, pid, born):
        return {"ws_mb": 4300, "private_mb": 5200, "cpu_sec": time.time() / 100} if self.alive(pid, born) else None
    def commit_mb(self): return self.commit
    def event(self, name): return self.events.setdefault(name, threading.Event())
    def set_event(self, h): h.set(); return True
    def close(self, h): self.mutexes.discard(h) if isinstance(h, str) else None
    def mutex(self, name):
        if name in self.mutexes:
            return None
        self.mutexes.add(name)
        return name
    def allow_foreground(self, pid): pass
    def lock_front(self, on):                   # 前面の固定。on の後は、必ず off で終わる事
        self.locks = getattr(self, "locks", []) + [bool(on)]
        return True

    def front(self): return 1
    def give_front(self, h): return True
    def drop_front(self, pid, done): return None
    def front_state(self, pid): return "other"
    def fine_timer(self, on): pass
    def to_front(self, h): return True
    def hung(self, h): return False
    def veil(self, pid, done): pass
    def unveil(self, done): pass
    def titles(self, pid): return []
    def waiting(self, pid): return []
    def has_main(self, pid): return bool(self.procs[pid]["alive"])
    def mayas(self): return {p for p, d in list(self.procs.items()) if d["alive"] and p != os.getpid()}

    def windows(self, pid):
        """core.standby.shown_windows の代わり。"""
        d = self.procs.get(pid) or {}
        return ["Autodesk Maya"] if d.get("alive") and d.get("shown") else []
    def screens(self): return "a"

    def hidden(self):
        return [p for p, d in self.procs.items() if d["alive"] and "id" in d and not d["shown"]]

    def normal(self):
        """普通に起動した Maya。"""
        self.n += 1
        self.procs[self.n] = {"born": time.time(), "alive": True, "shown": True}
        return self.n

    def launch(self, env, flags, hidden):
        self.n += 1
        pid = self.n
        d = self.procs[pid] = {"born": time.time(), "alive": True, "shown": False,
                               "id": env["PLSSTANDBY_ID"], "ready": False, "port": None}
        self.launched.append(pid)
        self.flags.append((flags, hidden))
        # 前に出すよう頼んだ物は、窓がまだでも «渡した Maya»。裏の数には入れない
        asked = lambda p: self.event("Local\\plsstandby.%s.show" % self.procs[p]["id"]).is_set()
        self.max_hidden = max(self.max_hidden, sum(not asked(p) for p in self.hidden()))
        threading.Thread(target=self._maya, args=(pid, d), daemon=True).start()
        return pid

    def _p(self, d, k):
        return os.path.join(self.base, "%s.%s.json" % (d["id"], k))

    def _w(self, d, k, v):
        with open(self._p(d, k) + "x", "w") as f:
            json.dump(v, f)
        os.replace(self._p(d, k) + "x", self._p(d, k))

    def _maya(self, pid, d):
        n = "Local\\plsstandby.%s." % d["id"]
        show, ret = self.event(n + "show"), self.event(n + "retire")
        self._w(d, "boot", {"pid": pid, "created": d["born"]})
        t = time.time()
        while d["alive"]:
            if show.is_set() and not self.deaf and not d["shown"]:
                d["shown"] = True
                self._w(d, "shown", {})
            if ret.is_set() and not d["shown"]:
                d["alive"] = False
                return
            if not d["ready"] and time.time() - t > self.prep and not self.hold_prep:
                d["ready"] = True
                self._w(d, "ready", {"pid": pid, "hwnd": 1, "marks": []})
            if d["ready"] and d["shown"] and not d.get("done"):
                d["done"] = True
                try:
                    os.replace(self._p(d, "req"), self._p(d, "taken"))
                except OSError:
                    continue
                with open(self._p(d, "taken"), encoding="utf-8") as f:
                    req = json.load(f)
                d["port"] = req["port"]
                _here.at = (self, pid)
                time.sleep(self.slow_open)
                res = {"ok": True, "error": ""}
                try:
                    if req.get("python") and self.run_code:
                        exec(compile(req["python"], "<req>", "exec"), {"__name__": "__plsstandby_request__"})
                except SystemExit:                  # 開いている途中で落ちた
                    d["alive"] = False
                    return
                except Exception as e:
                    res = {"ok": False, "error": str(e)}
                self._w(d, "result", res)
            time.sleep(0.005)
