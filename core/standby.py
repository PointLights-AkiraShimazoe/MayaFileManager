# -*- coding: utf-8 -*-
"""Maya の裏起動（2026-12-26）。Qt は使わない。

使用中の Maya とは別に、起動済みの Maya を 1 つ裏で待たせておき、«開く» で前に出す。
待たせる仕事そのものは同梱の部品 plsstandby/（元は plsFastStart/plsstandby。直す時は元を直して
フォルダごと差し替える）。ここは MFM との間: 起動の条件、Maya へ渡すコード、連携（bridge）の確認。

Host はプロセスに 1 つ。窓の作り直し（言語・テーマ）では作り直さない。main.py が終了時に閉じる。
"""
import json
import os
import re
import threading
import time
import uuid

from core.diag import swallow as _swallow
from core.side_lane import Lane

KEY = "maya_standby"          # 設定。既定 OFF
_host = None
LANE = Lane("mfm-standby")    # 部品への頼み。部品の鍵は、止まった窓の返事を待つ間も掛かっている事がある
_last = {}                    # 最後に返ってきた状態
STARTED = None                # host.start に渡した条件（同じなら呼び直さない）
SPLASH = re.compile(r"^Maya-?\s?\d*$")      # Maya の起動画面の題名
# 裏で起動する時だけの、前面を取らせないための手当て（試験で入り切りする）
NOSPLASH = True               # 引数に -nosplash を足す。前面を取るのは起動画面なので、それを出さない
FRONT_MODE = "allow"          # 待つ Maya が窓を有効にした時: "allow" 許してすぐ返す / "deny" 断る
LOCK_FRONT = False            # 起動の間、前面の切り替えを固定する（全部のアプリに効く）
JOBS = []                     # 結果待ちの起動（窓を作り直しても引き継ぐ。ui/maya_standby.py）


def host(create=True):
    global _host
    if _host is None and create:
        import plsstandby
        from core.maya_version import launch_log
        launch_log("standby: plsstandby %s" % plsstandby.__version__)
        _host = plsstandby.Host(log=lambda t: launch_log("standby: " + t))
    return _host


def close():
    """アプリの終わり。待機中の Maya を終わらせる（最長 2 秒）。渡した Maya には触らない。"""
    global _host, STARTED
    h, _host, STARTED = _host, None, None
    count_mayas(False)
    MINE.clear()
    del JOBS[:]
    _last.clear()
    if h is not None:
        try:
            h.close()
        except Exception as _e:
            _swallow(_e, "core/standby.py close")


def make_spec(inst, args, env, wrapper):
    """起動の条件。どれか 1 つでも違えば別の Maya とみなす（key）。"""
    args, env, wrapper = list(args or []), dict(env or {}), wrapper or ""

    def launch(env_extra, creationflags, hidden):
        from core.maya_version import launch_maya
        merged = dict(env)
        merged.update(env_extra)
        quiet = ["-nosplash"] if hidden and NOSPLASH and "-nosplash" not in args else []
        return launch_maya(inst, extra_args=quiet + args or None, env_extra=merged, wrapper=wrapper,
                           creationflags=creationflags, hidden=hidden)
    return {"key": {"version": str(inst.version), "exe": str(inst.executable), "args": args,
                    "env": env, "wrapper": wrapper},
            "version": str(inst.version), "bin": os.path.dirname(str(inst.executable)),
            "launch": launch, "indirect": bool(wrapper), "lock_front": LOCK_FRONT, "front_mode": FRONT_MODE}


def ask(fn, wait=0.2):
    """部品への頼みを、画面を待たせずに行う。(返ってきたか, 戻り値)。頼んだ順に必ず行われる。"""
    return LANE.run(fn, wait)


def read(fn, wait=0.2):
    """値を聞くだけの頼み。部品が返事をしない間は、溜めずに (False, None) を返す。"""
    return (False, None) if LANE.late() else LANE.run(fn, wait)


def state(h) -> dict:
    """部品の今の状態。返ってこない時は、最後に分かっていた物。"""
    def _read():
        _last["host"], _last["state"] = h, h.state()
    read(_read)
    return dict(_last["state"]) if _last.get("host") is h else {"state": "waiting", "reason": ""}


def stuck() -> bool:
    """部品が返事をしていない。この間の «起動» と «開く» は、普通の起動で行う。"""
    return LANE.late()


# ── 準備の長さ ─────────────────────────────────────────────────
class Prep:
    """準備 1 回ぶんの、段ごとの秒数と混み具合。測った事だけを持ち、原因は決めつけない。

    段の名前は部品の state()["step"]。準備が済んだ時と、普段より長くなった時に記録へ残す。"""
    SLOW = 40.0                   # 前回の秒数が無い時に «普段より長い» とみなす秒数
    BUSY, IDLE = 80.0, 0.1        # PC 全体の CPU（%）、待つ Maya の CPU（コア数）
    EVERY = 3.0                   # 混み具合を測る間隔

    def __init__(self, log=None, clock=time.monotonic, times=None):
        from core.autostart import _cpu_times          # 向こうもこのファイルを読むので、使う時に読む
        self._log, self._clock, self._times = log, clock, times or _cpu_times
        self._clear()

    def _clear(self, pid=None):
        self.pid, self.t0, self.steps, self.step, self.at = pid, self._clock(), [], None, self._clock()
        self.told, self.pc, self._cpu = False, None, None

    def feed(self, s):
        """今の状態を受け取る。普段より長い準備の間だけ、分かる事を返す。"""
        now, st = self._clock(), s.get("state")
        if st not in ("preparing", "blocked") or s.get("pid") != self.pid:
            if st == "ready" and self.pid and s.get("pid") == self.pid:
                self._mark(None, now)
                self._write("準備の内訳")
            self._clear(s.get("pid") if st in ("preparing", "blocked") else None)
            if self.pid is None:
                return None
            self.t0 = now - float(s.get("elapsed") or 0)
            self.at = self.t0
        if s.get("step") not in (None, "slow", self.step):      # slow は段の名前ではない。前の段のまま数える
            self._mark(s["step"], now)
        self._look(now)
        last = s.get("last_prep")
        if now - self.t0 <= max(self.SLOW, 2 * (last or 0)) or st == "blocked":
            return None
        load = s.get("load") or {}
        cores = load.get("cpu_percent", 100.0) / 100.0 * (os.cpu_count() or 1)
        got = {"step": self.step or "starting", "sec": now - self.at,
               "pc": self.pc if (self.pc or 0) >= self.BUSY else None, "idle": cores < self.IDLE}
        if not self.told:
            self.told = True
            self._write("準備が普段より長い", now, "裏の Maya の CPU %.2f コア" % cores if load else "")
        return got

    def _mark(self, step, now):
        if self.step is not None:
            self.steps.append((self.step, now - self.at))
            self.at = now
        self.step = step

    def _look(self, now):
        if self._cpu is None or now - self._cpu[0] >= self.EVERY:
            t = self._times()
            if t and self._cpu and self._cpu[1] and t[1] > self._cpu[1][1]:
                self.pc = 100.0 * (1.0 - (t[0] - self._cpu[1][0]) / float(t[1] - self._cpu[1][1]))
            self._cpu = (now, t)

    def _write(self, what, now=None, more=""):
        steps = self.steps + ([(self.step, now - self.at)] if now is not None and self.step else [])
        parts = ["%s %.1f 秒" % x for x in steps] + (["PC の CPU %.0f%%" % self.pc] if self.pc is not None else [])
        text = "standby: %s（pid %s）: %s" % (what, self.pid, "、".join(parts + ([more] if more else [])))
        if self._log is None:
            from core.maya_version import launch_log
            launch_log(text)
        else:
            self._log(text)


# ── 連携（bridge）──────────────────────────────────────────────
def bridge_problem(version, env=None) -> str:
    """この Maya を裏で待たせられない理由。"" = 使える / "none" = 連携が無い / "old" = MFM の入れた古い連携 /
    "custom" = 古く、MFM の書いたままでもない / "appdir" = 別の設定フォルダを使う起動設定 /
    "first" = その版をまだ一度も使っていない。

    見るのは、その版の Maya が実際に読む方（版別が共通より先）。合図を受け取る口が無い Maya を裏で起動すると、
    準備済みにならず、呼んでも出てこない。"""
    from core import maya_bridge as mb
    other = next((v for k, v in (env or {}).items() if k.upper() == "MAYA_APP_DIR"), None)
    if other and os.path.normcase(os.path.normpath(other)) != os.path.normcase(os.path.normpath(mb.maya_app_dir())):
        return "appdir"
    where = mb.module_in_use(version)
    if where is False:
        return "none"
    if (mb.module_snippet_version(where) or 0) >= mb.STANDBY_SNIPPET:
        return "" if has_prefs(version) else "first"
    return "old" if mb.module_untouched(where) else "custom"


def has_prefs(version) -> bool:
    """その版の Maya の設定ができているか。

    まだ無い版は、起動の途中で最初の質問の窓を出して止まる。裏では誰も答えられず、準備が終わらない。
    設定は Maya を閉じる時に書かれる。日本語の Maya は、版のフォルダの下の ja_JP に置く。"""
    from core import maya_bridge as mb
    top = os.path.join(mb.maya_app_dir(), str(version))
    return any(os.path.isfile(os.path.join(top, sub, "prefs", "userPrefs.mel"))
               for sub in ("", "ja_JP", "zh_CN", "en_US"))


def update_bridge(version) -> list:
    """連携を今の版にする。共通と版別のうち、MFM の書いたままの古い物だけ。どちらにも無ければ共通へ入れる。

    書き換える前の物は、MFM の記録の隣（bridge_backup）へ写す。動いている Maya は起動時に読み込み済みなので、
    そのまま動き続ける（新しい連携は次の起動から）。"""
    from core import maya_bridge as mb
    if mb.module_in_use(version) is False:
        return [mb.install_bridge(None)]
    out = []
    for v in (None, str(version)):
        if (mb.module_snippet_version(v) or mb.STANDBY_SNIPPET) < mb.STANDBY_SNIPPET and mb.module_untouched(v):
            _keep_bridge(v)
            out.append(mb.install_bridge(v))
    return out


def _keep_bridge(version):
    import shutil
    from core import maya_bridge as mb
    from core.log_dir import user_log_dir
    to = os.path.join(os.path.dirname(user_log_dir()), "bridge_backup",
                      "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), version or "all"))
    os.makedirs(to, exist_ok=True)
    for p in (mb.bridge_mod_path(version), mb.bridge_module_usersetup(version)):
        shutil.copy2(p, to)
    mb.bridge_log("standby: 前の連携を %r へ写した" % (to,))


# ── 動いている Maya ───────────────────────────────────────────
MINE = set()                  # 裏で起動し、まだ窓が出ていない Maya の番号。接続先にも «使用中» にも入れない
PIDS = set()                  # 今ある maya.exe の番号（_count が 0.5 秒ごとに書く）
_counting = None
SETTLE = None                 # Windows と同時に開始した時だけ。落ち着くのを見る物（core/autostart.py）


def count_mayas(on: bool):
    """Maya を数え続ける / やめる。1 回に十数ミリ秒かかるため、画面とは別のスレッドで数える。"""
    global _counting
    if on and _counting is None:
        _counting = threading.Event()
        threading.Thread(target=_count, args=(_counting,), name="mfm-maya-count", daemon=True).start()
    elif not on and _counting is not None:
        _counting.set()
        _counting = None


def _count(stop):
    while not stop.is_set():
        try:
            h = _host
            if h is not None:
                now = set(h.win.mayas())
                PIDS.symmetric_difference_update(PIDS ^ now)
        except Exception as _e:
            _swallow(_e, "core/standby.py _count")
        stop.wait(0.5)


def look(state) -> int:
    """裏の Maya の番号を覚え、«使用中» の数を返す。人の Maya は、実際のプロセスから裏の分を引いて数える。"""
    if state.get("pid"):
        MINE.add(int(state["pid"]))
    busy = {j.get("pid") for j in JOBS} | {state.get("pid")}
    for p in list(MINE):
        if p not in PIDS and p not in busy:
            MINE.discard(p)
    return len(PIDS - MINE)


def shown_windows(pid) -> list:
    """その番号のプログラムが、人に見える形で出している窓の題名。隠してある窓（クローク）と起動画面は数えない。"""
    if os.name != "nt" or not pid:
        return []
    import ctypes
    from ctypes import wintypes as W
    u, d = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
    kind = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u.EnumWindows.argtypes = [kind, W.LPARAM]
    u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.c_void_p]
    u.IsWindowVisible.argtypes = [W.HWND]
    u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
    d.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]
    out, q, cloaked, buf = [], W.DWORD(), ctypes.c_int(), ctypes.create_unicode_buffer(200)

    def see(h, _l):
        u.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid and u.IsWindowVisible(h) and u.GetWindowTextW(h, buf, 200):
            cloaked.value = 0
            d.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
            if not cloaked.value and not SPLASH.match(buf.value):
                out.append(buf.value)
        return True
    u.EnumWindows(kind(see), 0)
    return out


# ── Maya へ渡すコード ──────────────────────────────────────────
def request_code(expr: str, out: str) -> str:
    """commandPort 用の «単一の式» を、結果をファイルへ残す形に包む。

    パスやコードは repr で埋め込む（日本語・空白・引用符・& が入っても壊れない）。"""
    return ("import json as _j, os as _o, __main__ as _m\n"
            "_r = eval(compile(%r, '<MayaFileManager>', 'eval'), _m.__dict__)\n"
            "with open(%r + '.tmp', 'w', encoding='utf-8') as _f:\n"
            "    _j.dump(None if _r is None else str(_r), _f)\n"
            "_o.replace(%r + '.tmp', %r)\n" % (expr, out, out, out))


def new_result_path() -> str:
    """部品の置き場に作る（受け取れずに残った物は、部品が 1 日後に片付ける）。"""
    return os.path.join(host().base, "mfm_%s.result.json" % uuid.uuid4().hex)


def take_result(path: str):
    """結果を読んで消す。無ければ None。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = None
    try:
        os.remove(path)
    except OSError:
        pass
    return got
