# -*- coding: utf-8 -*-
"""呼び出す側。待機中の Maya を PC 全体で 1 つだけ持ち、渡したら次を用意する。

どの口も画面を止めない（待つ仕事は中のスレッドがする）。
閉じてよいのは「まだ誰にも渡していない」と確かめられる Maya だけ。番号と起動時刻の両方で見分ける。
"""
import itertools
import os
import shutil
import threading
import time
import uuid

from . import files

TICK = 0.5
PREP_LIMIT = 240.0            # 準備がこの秒数を超えたら「時間がかかっている」とみなす
TAKE_LIMIT = 60.0             # 準備済みの Maya が、この秒数で依頼を受け取らなければ失敗
SETTLE = 3.0                  # 変更が落ち着くのを待つ秒数（条件の切り替え、ツールの更新）
CHECK = 10.0                  # 変更を調べる間隔
HANG_CHECK, HANG_MAX = 10.0, 6
REFILL = 3.0                  # 渡した Maya がシーンを開き終えてから、次を用意するまで
REFILL_MAX = 30.0             # 開き終わらなくても、この秒数で次を用意する
LOCK_MAX = 10.0               # 前面の固定を続ける上限
WATCH_MAX = 7.0               # 準備の後、前面が戻らなくても見張りを終えるまで（画面のロック中など）
GIVE_TRIES = 3                # 前面を返せない時に、頼み直す回数
STUCK = 30.0                  # 準備の途中で、窓を出したまま何もしない時間がこの秒数続いたら、返事待ちとみなす
MAX_AGE = 12 * 3600.0         # 長く待たせた物は作り直す
BACKOFF = (5.0, 60.0, 300.0, 900.0, 3600.0)   # 失敗の後、自分でやり直すまでの秒数
MAX_FAILS = 3                 # 続けて失敗したら failed と表示する（やり直しは続ける）
RECHECK = (300.0, 900.0, 3600.0)     # 返事待ち・時間がかかり過ぎの Maya を作り直すまでの秒数
POKE_GAP = 60.0               # 作ったばかりの物は、人の Maya が閉じても作り直さない
NO_AGENT = 10.0               # 本体の窓ができてから、この秒数で agent が名乗らなければ、連携が入っていない
NO_AGENT_WAIT = 900.0         # その時に、もう一度試すまでの秒数
SHOWN_LIMIT = 1800.0          # 前に出した後、人が窓に答えるのを待つ上限
REBUILD_GAP = 60.0            # 更新による作り直しの最短の間隔
MIN_COMMIT_MB, MIN_COMMIT_RATE = 8192, 0.20
GONE = 3.0                    # 終わる合図の後、残っていたら閉じるまでの秒数
KEEP_TICKETS = 20

BELOW_NORMAL = 0x00004000


def default_base():
    root = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(root, "PLsTools", "standby")


def request_hold(seconds, reason="", base=None):
    """ビルドや導入の間、待機中の Maya を閉じて作らせない（MFM とは別のプロセスから呼んでよい）。"""
    base = base or default_base()
    os.makedirs(base, exist_ok=True)
    files.write_json(os.path.join(base, "hold.json"), {"until": time.time() + float(seconds), "reason": reason})


def release_hold(base=None):
    files.remove(os.path.join(base or default_base(), "hold.json"))


class _Slot:
    def __init__(self, spec):
        self.id, self.spec = uuid.uuid4().hex[:12], spec
        self.phase = "launching"             # launching → preparing → ready
        self.pid = self.born = None
        self.proc = self.show = self.retire = None
        self.t0, self.ready_at = time.time(), None
        self.front, self.locked, self.claimed = None, False, None
        self.info, self.changed, self.hangs, self.screens = {}, [], 0, None
        self.cpu, self.load, self.busy_at = None, None, time.time()
        self.step, self.blocked, self.recheck_at, self.main_at = "starting", [], None, None


class Host:
    """start(spec) でオン、stop() でオフ、open(...) で呼び出し、state() で表示用の値。

    spec: {"key": 起動の条件（JSON にできる物。違えば別の Maya とみなす）,
           "version": "2027",
           "bin": maya.exe のあるフォルダ,
           "launch": launch(env_extra, creationflags, hidden) -> Popen（pid を持つ物）,
           "indirect": ラッパーの bat 経由なら True,
           "lock_front": 起動の間だけ前面の切り替えを固定する（既定は False）,
           "front_mode": "allow"（既定。Maya の中で窓が有効になるのは許し、すぐ返す）/ "deny"（断り、窓なしになったら返す）}
    """

    def __init__(self, base=None, win=None, log=None, tick=TICK):
        if win is None:
            from . import win
        self.win, self.base, self._log_fn, self._tick = win, base or default_base(), log, tick
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._slot = None                    # 待機中・準備中の 1 つ。渡した時点でここから外す
        self._dying = []                     # 終わる合図を送った物
        self._spec, self._spec_at = None, 0.0
        self._tickets, self._claims = {}, {}
        self._ids = itertools.count(1)
        self._in_use = []                    # [pid, 起動時刻]
        self._fails, self._next, self._why = 0, 0.0, ""
        self._last_prep, self._last_check, self._last_hang, self._last_rebuild = None, 0.0, 0.0, 0.0
        self._mayas, self._mayas_at, self._poked, self._rechecks = None, 0.0, "", 0
        self._given = []                     # 渡した Maya。いつ、どう終わったかを記録するためだけに持つ
        self._hold, self._mutex, self._closed, self._thread = None, None, False, None

    # ------------------------------------------------------------ 使う側の口
    def start(self, spec):
        """オンにする。条件が変わったら呼び直す（落ち着いてから作り直す）。"""
        with self._lock:
            old = self._spec
            self._spec = dict(spec)
            if old is None or old["key"] != spec["key"]:
                self._spec_at = time.time() if old is not None else 0.0
                self._fails, self._next, self._rechecks = 0, 0.0, 0
                self._why = "" if self._why in ("failed", "no_agent") else self._why
            elif self._why in ("failed", "no_agent"):
                self._fails, self._next, self._why = 0, 0.0, ""
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="plsstandby.host", daemon=True)
                self._thread.start()
        self._wake.set()

    def retry(self):
        """「作り直す」。失敗・返事待ちのどちらも、待たずにやり直す。準備済みの物も作り直す。"""
        with self._lock:
            self._fails, self._next, self._rechecks, self._last_rebuild = 0, 0.0, 0, 0.0
            self._why = "" if self._why in ("failed", "backoff", "no_agent") else self._why
            if self._slot is not None and self._slot.phase != "launching":
                self._retire("作り直す")
        self._wake.set()

    def stop(self):
        """オフにする。待機中・準備中の物だけを終わらせる。渡した Maya には触らない。"""
        with self._lock:
            self._spec, self._why = None, ""
            self._retire("off")
        self._wake.set()

    def close(self, wait=2.0):
        """使う側のアプリが終わる時。待っても残る物は閉じる。"""
        self.stop()
        with self._lock:
            self._closed = True
        end = time.time() + wait
        while time.time() < end and any(self._alive(s) for s in list(self._dying)):
            time.sleep(0.05)
        with self._lock:
            for s in self._dying:
                self._unlock(s)
                self._kill(s)
            self._dying = []
            if self._mutex:
                self.win.close(self._mutex)
                self._mutex = None
        self._wake.set()

    def open(self, key, file=None, port=None, python=None):
        """呼び出す。{"result": "handed"（準備済み）/ "adopted"（準備の途中）/ "unavailable", "ticket", "pid", "reason"}

        依頼は Maya の中で 1 回だけ、port → python（無ければ file を開く）の順に行う。
        """
        with self._lock:
            s, why = self._slot, ""
            if self._spec is None:
                why = "off"
            elif s is None:
                why = self._why or "none"
            elif s.spec["key"] != key:
                why = "different"
            elif s.changed:
                why = "changed"
            elif s.phase != "launching" and s.pid and not self._alive(s):
                why = "dead"
            if why:
                if self._why in ("failed", "backoff"):       # 人が使う時は、間を伸ばさずにもう一度試す
                    self._next = min(self._next, time.time() + REFILL_MAX)
                self._wake.set()
                return {"result": "unavailable", "ticket": None, "pid": None, "reason": why}
            ready = s.phase == "ready"
            n = next(self._ids)
            try:
                files.write_json(self._path(s, "req"), {"ticket": n, "file": file, "port": port, "python": python})
            except OSError as e:
                self._log("依頼を書けません: %r" % (e,))
                return {"result": "unavailable", "ticket": None, "pid": None, "reason": "io"}
            # 先に待機の印を外す。ここから後は、オフ・終了・片付けのどれも、この Maya を閉じない
            self._slot = None
            files.remove(os.path.join(self.base, "slot.json"))
            s.claimed = time.time()
            self._unlock(s)
            self.win.allow_foreground(s.pid)
            if not self.win.set_event(s.show):
                files.remove(self._path(s, "req"))
                self._dying.append(s)
                return {"result": "unavailable", "ticket": None, "pid": None, "reason": "signal"}
            if ready:
                self.win.to_front(s.info.get("hwnd"))
            now = time.time()
            self._tickets[n] = {"status": "pending", "error": "", "pid": s.pid, "began": False,
                                "how": "handed" if ready else "adopted", "time": now, "blocked": list(s.blocked)}
            self._claims[n] = s
            self._given.append(s)
            s.claimed = now
            self._next = now + REFILL_MAX
            self._log("%s: 依頼 %d を渡した（pid %s）" % (s.id, n, s.pid))
            if s.pid:
                self._use(s.pid, s.born)
            for k in sorted(self._tickets)[:-KEEP_TICKETS]:
                if self._tickets[k]["status"] != "pending":
                    del self._tickets[k]
        self._wake.set()
        return {"result": "handed" if ready else "adopted", "ticket": n, "pid": s.pid, "reason": "",
                "blocked": list(s.blocked)}

    def track(self, pid):
        """普通に起動した Maya を「使用中」に数える（表示用。閉じる事は無い）。"""
        born = self.win.created(pid)
        if born is not None:
            with self._lock:
                self._use(pid, born)

    def state(self):
        """表示用。数はプロセスの有無と起動時刻で数え直した値。"""
        with self._lock:
            s = self._slot
            if self._spec is None:
                st = "off"
            elif s is not None:
                st = "ready" if s.phase == "ready" and not s.changed else "blocked" if s.blocked else "preparing"
            else:
                st = "failed" if self._why in ("failed", "no_agent") else "paused" if self._why in (
                    "low_memory", "hold", "other", "backoff") else "waiting"
            self._in_use = [u for u in self._in_use if self.win.alive(*u)]
            return {"state": st, "reason": self._why if s is None else ("changed" if s.changed else ""),
                    "version": (self._spec or {}).get("version"),
                    "pid": s.pid if s else None,
                    "elapsed": round(time.time() - s.t0, 1) if s and s.phase != "ready" else None,
                    "last_prep": self._last_prep,
                    "blocked": list(s.blocked) if s else [],
                    "step": s.step if s and st in ("preparing", "blocked") else None,
                    "retry_in": self._retry_in(s, st),
                    "counts": {"ready": int(st == "ready"), "preparing": int(st in ("preparing", "blocked")),
                               "in_use": len(self._in_use)},
                    "load": dict(s.load) if s and s.load else None,
                    "tickets": {k: dict(v) for k, v in self._tickets.items()}}

    def cancel(self, n):
        """依頼を取り消す。True なら、その Maya がシーンを開く事は無いので、普通に起動してよい。

        前に出る前なら Maya も閉じる。前に出た後なら、人の Maya として残す。False は、もう開き始めたか、終わっている。
        """
        with self._lock:
            s = self._claims.get(n)
            return bool(s) and s.phase != "launching" and self._cancel(n, s, "cancelled")

    def _retry_in(self, s, st):
        """自分でやり直すまでの秒数。予定が無ければ None。"""
        at = s.recheck_at if s else self._next if self._why in ("failed", "backoff", "no_agent") else None
        return max(0, round(at - time.time())) if at else None

    def ticket(self, n):
        """{"status": "pending" / "opened" / "failed", "error", "began": 開き始めていたか, "pid"}"""
        with self._lock:
            t = self._tickets.get(n)
            return dict(t) if t else None

    # ------------------------------------------------------------ 中の仕事
    def _path(self, s, kind):
        return os.path.join(self.base, "%s.%s.json" % (s.id, kind))

    def _log(self, text):
        try:
            if self._log_fn:
                self._log_fn(text)
            os.makedirs(self.base, exist_ok=True)
            p = os.path.join(self.base, "standby.log")
            if os.path.isfile(p) and os.path.getsize(p) > 512 * 1024:
                os.replace(p, p + ".1")
            with open(p, "a", encoding="utf-8") as f:
                f.write("%s host[%d] %s\n" % (time.strftime("%m-%d %H:%M:%S"), os.getpid(), text))
        except Exception:
            pass

    def _use(self, pid, born):
        if [pid, born] not in self._in_use:
            self._in_use.append([pid, born])

    def _alive(self, s):
        return bool(s.pid) and s.born is not None and self.win.alive(s.pid, s.born)

    def _kill(self, s):
        """渡していない事が確かな物だけに使う。クラッシュ報告などの残骸も片付ける。"""
        if not s.pid or s.born is None:
            return
        for p, b in self.win.leftovers(s.pid, s.born, s.spec.get("bin")):
            self.win.kill(p, b)
        if self._alive(s):
            self._log("%s: 閉じる pid %s → %s" % (s.id, s.pid, self.win.kill(s.pid, s.born)))

    def _retire(self, why):
        s, self._slot = self._slot, None
        if s is None:
            return
        self._log("%s: 終わらせる（%s）" % (s.id, why))
        self.win.set_event(s.retire)
        s.dying = time.time()
        self._dying.append(s)

    def _drop(self, s):
        for h in (s.show, s.retire):
            self.win.close(h)
        s.show = s.retire = None
        for k in ("boot", "ready", "req", "taken", "shown", "result", "cancelled", "blocked", "step"):
            files.remove(self._path(s, k))

    def _run(self):
        while True:
            try:
                self._step()
            except Exception as e:
                self._log("step: %r" % (e,))
            with self._lock:
                if self._closed:
                    return
            self._wake.wait(self._tick)
            self._wake.clear()

    def _step(self):
        now = time.time()
        if self._mutex is None:
            with self._lock:
                if self._spec is None or self._closed:
                    return
                self._mutex = self.win.mutex("Local\\plsstandby.host")
                if self._mutex is None:
                    self._why = "other"          # ほかの MFM が受け持っている
                    return
                self._why = ""
            os.makedirs(self.base, exist_ok=True)
            self._sweep()
        self._see_mayas(now)
        self._bury(now)
        self._follow_claims(now)
        self._follow_slot(now)
        self._fill(now)

    def _see_mayas(self, now):
        """人の Maya が 1 本でも閉じたら、失敗・返事待ちを見直す（窓に答えた、ライセンスが空いた、など）。"""
        if now - self._mayas_at < CHECK / 5:
            return
        self._mayas_at = now
        for s in list(self._given):
            code = s.proc.poll() if hasattr(s.proc, "poll") else None
            if code is not None or (s.pid and not self._alive(s)):
                self._given.remove(s)
                self._log("%s: 渡した Maya が終わった（pid %s、渡して %.0f 秒後、終了コード %s）" % (
                    s.id, s.pid, now - s.claimed, "不明" if code is None else hex(code & 0xFFFFFFFF)))
        with self._lock:
            ours = {s.pid for s in self._dying + [self._slot] if s}
            old, self._mayas = self._mayas, self.win.mayas() - ours
            if old is None or not old - self._mayas - ours:
                return
            if self._why in ("failed", "backoff"):
                self._next = min(self._next, now + REFILL)
            elif self._slot is not None and self._slot.recheck_at:
                self._poked = "人の Maya が閉じた"

    def _sweep(self):
        """前の回が落ちた時の残り。待機の印があり、一度も前に出ていない Maya だけを閉じる。"""
        old = files.read_json(os.path.join(self.base, "slot.json"))
        if old and old.get("pid") and old.get("born") is not None:
            shown = any(os.path.isfile(os.path.join(self.base, "%s.%s.json" % (old["id"], k)))
                        for k in ("req", "taken", "shown"))
            if not shown and self.win.alive(old["pid"], old["born"]):
                self._log("前の回の残りを閉じる: pid %s" % old["pid"])
                for p, b in self.win.leftovers(old["pid"], old["born"], old.get("bin")):
                    self.win.kill(p, b)
                self.win.kill(old["pid"], old["born"])
        files.remove(os.path.join(self.base, "slot.json"))
        for n in os.listdir(self.base):              # 渡した直後の依頼を消さないよう、古い物だけ
            p = os.path.join(self.base, n)
            try:
                if n.endswith((".json", ".tmp")) and n != "hold.json" and time.time() - os.path.getmtime(p) > 86400:
                    files.remove(p)
            except OSError:
                pass

    def _bury(self, now):
        with self._lock:
            dying = list(self._dying)
        for s in dying:
            if s.phase == "launching":
                continue                          # 起動の呼び出しが戻るまで待つ
            self._boot(s)
            if self._alive(s) and now - getattr(s, "dying", now) < GONE:
                continue
            self._kill(s)
            with self._lock:
                if s in self._dying:
                    self._dying.remove(s)
            self._drop(s)

    def _boot(self, s):
        """ラッパー経由で番号が違う時は、Maya が名乗った番号を使う。"""
        b = files.read_json(self._path(s, "boot"))
        if b and b.get("pid") and b["pid"] != s.pid and b.get("created") is not None and b["created"] >= s.t0 - 1:
            s.pid, s.born, s.spec["indirect"] = b["pid"], b["created"], False
            return True
        if b:
            s.spec["indirect"] = False
        return False

    def _follow_claims(self, now):
        with self._lock:
            claims = list(self._claims.items())
        for n, s in claims:
            t = self._tickets[n]
            if s.phase == "launching":
                continue
            if self._boot(s) or t["pid"] is None:
                with self._lock:
                    t["pid"] = s.pid
                    if s.pid and s.born is not None:
                        self._use(s.pid, s.born)
            t["began"] = t["began"] or os.path.isfile(self._path(s, "taken"))
            res = files.read_json(self._path(s, "result"))
            if res:
                self._settle(n, s, "opened" if res.get("ok") else "failed", res.get("error", ""))
                continue
            if not self._alive(s) and not s.spec.get("indirect"):
                self._settle(n, s, "failed", "exited")
                continue
            if self._agentless(s, now):          # 合図を聞く相手がいない。見えないまま残さない
                self._cancel(n, s, "no_agent")
                continue
            shown = os.path.isfile(self._path(s, "shown"))
            limit = SHOWN_LIMIT if shown and t["how"] == "adopted" else TAKE_LIMIT if t["how"] == "handed" else max(TAKE_LIMIT, PREP_LIMIT - (s.claimed - s.t0))
            if not t["began"] and now - s.claimed > limit:
                self._cancel(n, s, "timeout")

    def _cancel(self, n, s, error):
        """Maya が依頼を受け取る前に取り消せた時だけ True。後から同じシーンを開く事は無い。"""
        try:
            os.replace(self._path(s, "req"), self._path(s, "cancelled"))
        except OSError:
            return False
        if not os.path.isfile(self._path(s, "shown")):
            self._kill(s)                        # 一度も見えていない。残すと見えない Maya になる
        self._settle(n, s, "failed", error)
        return True

    def _settle(self, n, s, status, error):
        with self._lock:
            self._tickets[n].update(status=status, error=error)
            self._claims.pop(n, None)
            if error == "no_agent":
                self._why, self._next = "no_agent", time.time() + NO_AGENT_WAIT
            else:                                # 渡した Maya の失敗は、裏の準備の失敗に数えない
                self._next = min(self._next, time.time() + REFILL)
                if status == "opened":
                    self._fails = 0
        self._log("%s: 依頼 %d → %s %s" % (s.id, n, status, error))
        self._drop(s)

    def _failed(self):
        self._fails += 1
        self._why = "failed" if self._fails >= MAX_FAILS else "backoff"
        self._next = time.time() + BACKOFF[min(self._fails, len(BACKOFF)) - 1]

    def _follow_slot(self, now):
        with self._lock:
            s = self._slot
        if s is None or s.phase == "launching":
            return
        self._boot(s)
        if not self._alive(s) and not s.spec.get("indirect"):
            with self._lock:
                if self._slot is not s:
                    return
                self._slot = None                # 落ちた物は、すぐ数から外す
                self._failed()
                s.dying = 0
                self._dying.append(s)            # 残骸の片付けへ
            self._log("%s: 待機中の Maya が落ちた（pid %s）" % (s.id, s.pid))
            return
        self._measure(s, now)
        if s.phase == "preparing":
            info = files.read_json(self._path(s, "ready"))
            if info:
                with self._lock:
                    s.info, s.phase, s.ready_at = info, "ready", now
                    s.screens = self.win.screens()
                    self._last_prep, self._fails, self._rechecks = round(now - s.t0, 1), 0, 0
                    s.blocked, s.recheck_at = [], None
                self._log("%s: 準備済み（%.1f 秒）" % (s.id, now - s.t0))
                if info.get("marks") is None:
                    s.info["marks"] = []
            else:
                self._progress(s, now)
                if self._slot is not s:
                    return
        why = ""
        with self._lock:
            spec = self._spec
        if spec is None or (spec["key"] != s.spec["key"] and now - self._spec_at >= SETTLE):
            why = "条件の切り替え"
        elif self._on_hold(now):
            why = "ビルド・導入のため"
        elif s.recheck_at and (now >= s.recheck_at or (self._poked and now - s.t0 >= POKE_GAP)):
            why = self._poked or "時間を置いてもう一度試す"
            self._rechecks += not self._poked
        elif s.phase == "ready":
            if now - self._last_check >= CHECK:
                self._last_check = now
                gone = files.changed(s.info.get("marks"))
                if self.win.screens() != s.screens:
                    gone.append("モニターの構成")
                if gone and gone != s.changed:
                    self._log("%s: 変わった物 %d 件: %s" % (s.id, len(gone), gone[0]))
                    s.changed, s.changed_at = gone, now
            if s.changed and now - s.changed_at >= SETTLE and now - self._last_rebuild >= REBUILD_GAP:
                self._last_rebuild, why = now, "更新があった"
            elif now - s.ready_at > MAX_AGE:
                why = "長く待たせた"
            elif now - self._last_hang >= HANG_CHECK:
                self._last_hang = now
                s.hangs = s.hangs + 1 if self.win.hung(s.info.get("hwnd")) else 0
                if s.hangs >= HANG_MAX:
                    why = "応答しない"
        if why:
            with self._lock:
                self._poked = ""
                if self._slot is s:
                    self._retire(why)

    def _agentless(self, s, now):
        """本体の窓ができたのに agent が名乗らない。秒数だけでは決めない（userSetup が数分待つ環境がある）。"""
        if os.path.isfile(self._path(s, "boot")) or not s.pid or not self.win.has_main(s.pid):
            s.main_at = None
            return False
        s.main_at = s.main_at or now
        return now - s.main_at > NO_AGENT

    def _progress(self, s, now):
        """準備の途中の様子。止まっていても閉じない。「開く」で前に出せば、人が窓に答えて続きから使える。"""
        boot = os.path.isfile(self._path(s, "boot"))
        if self._agentless(s, now):                           # 合図が届かない Maya は「開く」に使えない。溜めずに閉じる
            with self._lock:
                if self._slot is s:
                    self._why, self._next = "no_agent", now + NO_AGENT_WAIT
                    self._retire("Maya の側の連携が動いていない")
            return
        told = files.read_json(self._path(s, "blocked"))      # Maya の中から見た方が確か。進めば agent が消す
        names = (told.get("windows") or ["?"]) if told else []
        if boot and not told and now - s.busy_at > STUCK:              # Maya の中が答えられないほど止まっている時
            names = self.win.waiting(s.pid)
        slow = now - s.t0 > PREP_LIMIT
        step = (files.read_json(self._path(s, "step")) or {}).get("step") or "starting"
        with self._lock:
            if names != s.blocked:
                self._log("%s: %s" % (s.id, "窓が返事を待っている: %s" % names if names else "窓の返事待ちが解けた"))
            if slow and s.step != "slow" and not names:
                self._log("%s: 準備に時間がかかっている（%s）" % (s.id, step))
            s.blocked, s.step = names, "answer" if names else "slow" if slow else step
            if not names and not slow:
                s.recheck_at, self._poked = None, ""
            elif not s.recheck_at:
                s.recheck_at = now + RECHECK[min(self._rechecks, len(RECHECK) - 1)]

    def _measure(self, s, now):
        m = self.win.load(s.pid, s.born) if s.pid else None
        if not m:
            return
        cpu = 0.0
        if s.cpu and now > s.cpu[0]:
            cpu = max(0.0, (m["cpu_sec"] - s.cpu[1]) / (now - s.cpu[0]) / (os.cpu_count() or 1) * 100.0)
        if s.cpu is None or now - s.cpu[0] >= 1.5 or s.load is None:
            if s.cpu is None or m["cpu_sec"] - s.cpu[1] > 0.1 * (now - s.cpu[0]):
                s.busy_at = now                  # 1 コアの 1 割より使っていれば、まだ進んでいる
            s.cpu = (now, m["cpu_sec"])
            s.load = {"pid": s.pid, "ws_mb": m["ws_mb"], "private_mb": m["private_mb"], "cpu_percent": round(cpu, 1)}

    def _on_hold(self, now):
        h = files.read_json(os.path.join(self.base, "hold.json"))
        return bool(h) and float(h.get("until") or 0) > now

    def _fill(self, now):
        with self._lock:
            spec = self._spec
            if spec is None or self._slot is not None or self._closed:
                return
            if self._dying:                      # 前の物が消えてから次を作る（裏は常に 1 つまで）
                return
            if self._claims and now < self._next:
                return
            if now < self._next or now - self._spec_at < SETTLE:
                return
            if self._on_hold(now):
                self._why = "hold"
                return
            free, total = self.win.commit_mb()
            if free < max(MIN_COMMIT_MB, total * MIN_COMMIT_RATE):
                if self._why != "low_memory":
                    self._log("メモリが足りないため見送り: 残り %d MB / %d MB" % (free, total))
                self._why = "low_memory"
                return
            self._why = ""
            s = _Slot(dict(spec))
            s.show = self.win.event("Local\\plsstandby.%s.show" % s.id)
            s.retire = self.win.event("Local\\plsstandby.%s.retire" % s.id)
            self._slot = s
        agent = os.path.join(self.base, "agent.py")   # EXE の展開先は消えるため、残る場所へ写す
        try:
            shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent.py"), agent)
            me = os.getpid()
            env = {"PLSSTANDBY_AGENT": agent, "PLSSTANDBY_ID": s.id, "PLSSTANDBY_BASE": self.base,
                   "PLSSTANDBY_PARENT": "%d:%r" % (me, self.win.created(me)),
                   "PLSSTANDBY_FRONT": spec.get("front_mode") or "allow"}
            with self._lock:                 # 呼び出しと競っても、固定を残さない
                s.front = self.win.front()
                if spec.get("lock_front") and self._slot is s and not s.claimed:
                    s.locked = bool(self.win.lock_front(True))
            s.proc = spec["launch"](env, BELOW_NORMAL, True)
            s.pid = int(s.proc.pid)
            s.born = self.win.created(s.pid)
        except Exception as e:
            self._log("%s: 起動できません: %r" % (s.id, e))
            self._unlock(s)
            with self._lock:
                s.phase, s.spec["indirect"] = "preparing", False
                if self._slot is s:
                    self._slot = None
                    self._failed()
                    self._drop(s)
            return
        threading.Thread(target=self._splash, args=(s,), name="plsstandby.splash", daemon=True).start()
        with self._lock:
            s.phase = "preparing"
            if self._slot is s:
                try:
                    files.write_json(os.path.join(self.base, "slot.json"),
                                     {"id": s.id, "pid": s.pid, "born": s.born, "bin": spec.get("bin")})
                except OSError as e:
                    self._log("slot.json を書けません: %r" % (e,))
        self._log("%s: 準備を始めた（pid %s）" % (s.id, s.pid))

    def _unlock(self, s):
        with self._lock:
            if s.locked:
                s.locked = False
                self.win.lock_front(False)

    def _give(self, s):
        """使っていた窓へ前面を返す。「開く」と競ったら、渡した Maya を優先する。"""
        with self._lock:
            return not s.claimed and self.win.give_front(s.front)

    def _splash(self, s):
        """agent が隠し始めるまでの間、窓を透明にしておく。呼び出されたらすぐ戻す。"""
        t0, veiled, took_at, seen, tries, next_try = time.time(), {}, None, None, 0, 0.0
        self.win.fine_timer(True)                # 1 ミリ秒ごとに見る（既定では約 16 ミリ秒ごとになる）
        try:
            while time.time() - t0 < 60.0 and self._alive(s) and not s.claimed:
                if os.path.isfile(self._path(s, "boot")):
                    time.sleep(0.3)              # agent の見張りが、今ある窓を隠し終えるのを待つ
                    break
                now = time.time()
                if now - t0 > LOCK_MAX:
                    self._unlock(s)
                self.win.veil(s.pid, veiled)
                took = self.win.drop_front(s.pid, veiled)
                if took:                         # 隠すのは Maya の手が空くまで効かないため、その場で元の窓へ返す
                    took_at = took_at or now
                    if tries < GIVE_TRIES and now >= next_try:     # 権利が無い時に続けて頼むと、タスクバーが点滅する
                        back = self._give(s)
                        tries, next_try = (0 if back else tries + 1), now + (0.0 if back else 0.3)
                        if [took, back] != seen:
                            self._log("%s: 前面を取ったので返した: %s → %s（前面の固定 %s）" % (s.id, took, back, s.locked))
                            seen = [took, back]
                else:
                    if took_at:
                        self._log("%s: 前面を取っていた時間 %.3f 秒" % (s.id, now - took_at))
                        took_at, tries = None, 0
                    s.front = self.win.front() or s.front      # 人が窓を切り替えたら、返す先も変える
                time.sleep(0.001)
        finally:
            self.win.fine_timer(False)
            self._unlock(s)
            self.win.unveil(veiled)
        self._watch(s)

    def _watch(self, s):
        """agent が動き出した後。返すのは agent の仕事で、ここは時間を記録し、agent が動けない時だけ代わりに返す。"""
        since, null, mine, total, tries, next_try, end = None, False, False, 0.0, 0, 0.0, None
        while self._alive(s) and not s.claimed and s not in self._dying:
            now = time.time()
            if s.phase == "ready" or s.recheck_at:
                end = end or now + 3.0           # 準備の直後に取る事もある
            if end and (now > end + WATCH_MAX or now > end and since is None):
                break
            who = self.win.front_state(s.pid)    # "other" / "maya" / "none"
            if who == "other":
                if since is not None and (now - since > 0.1 or not null):     # 切り替えの途中の短い「無し」は数えない
                    total += now - since
                    self._log("%s: 使っていた窓が前面でない時間 %.3f 秒（窓なし %s）" % (s.id, now - since, null))
                since, null, mine, tries, next_try = None, False, False, 0, 0.0
                s.front = self.win.front() or s.front
            else:
                since, null = since or now, null or who == "none"
                mine = mine or who == "maya"     # Maya と関係の無い「窓なし」（重いアプリへの切り替えなど）には手を出さない
                if mine and now - since > 0.25 and tries < GIVE_TRIES and now >= next_try:
                    self._give(s)
                    tries, next_try = tries + 1, now + 0.3
            time.sleep(0.005)
        if since is not None:
            total += time.time() - since
        self._log("%s: 前面でなかった時間の合計 %.3f 秒（agent の開始後）" % (s.id, total))
