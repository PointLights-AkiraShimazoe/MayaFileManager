# -*- coding: utf-8 -*-
"""待機する Maya の中で動く側。userSetup から、環境変数 PLSSTANDBY_AGENT がある時だけ読み込まれる。

1. 窓を見せずに起動を終える（DWM のクローク。窓の中では普段どおり「表示中」のまま）。
   窓は番号（HWND）だけで扱い、Qt の部品は包まない（消えかけの部品に触れて Maya が落ちる事があるため）
2. 準備ができたら、読み込んだ物の印を ready.json に書いて待つ
3. 「出る」合図が来たら窓を出し、預かった依頼（ポートを開く・シーンを開く）を 1 回だけ行う
4. 使われないまま「終わる」合図が来たか、呼び出し元が消えたら、設定を保存せずに終わる
出た後は普通の Maya。合図では絶対に終わらない。

このファイルは 1 つだけで動く（パッケージの他のファイルを読まない）。Maya 2022 以降（Python 3.7+）。
"""
import ctypes
import hashlib
import json
import os
import sys
import threading
import time
from ctypes import wintypes as W

ENV = ("PLSSTANDBY_AGENT", "PLSSTANDBY_ID", "PLSSTANDBY_BASE", "PLSSTANDBY_PARENT", "PLSSTANDBY_FRONT")
CLOAK = 13
S = {"id": "", "base": "", "parent": None, "released": False, "ready": False, "done": False,
     "cloaked": {}, "pending": set(), "late": 0, "main": 0, "hook": None, "on_show": [], "ports": [], "calm": 0, "told": False, "step": "", "act_at": 0.0, "deny": False, "t0": time.time()}
_lock = threading.RLock()
_created = threading.Event()
_acted = threading.Event()


def _p(kind):
    return os.path.join(S["base"], "%s.%s.json" % (S["id"], kind))


def _write(kind, data):
    p = _p(kind)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, p)


def _step(name):
    """いま何を待っているか。表示用。"""
    if S["step"] != name:
        S["step"] = name
        _write("step", {"step": name})


def _log(text):
    try:
        with open(os.path.join(S["base"], "standby.log"), "a", encoding="utf-8") as f:
            f.write("%s maya[%d] %s\n" % (time.strftime("%m-%d %H:%M:%S"), os.getpid(), text))
    except OSError:
        pass


# ---------------------------------------------------------------- Windows
def _dll():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for f, res, args in (
            (k.OpenEventW, W.HANDLE, [W.DWORD, W.BOOL, W.LPCWSTR]),
            (k.OpenProcess, W.HANDLE, [W.DWORD, W.BOOL, W.DWORD]),
            (k.GetCurrentProcess, W.HANDLE, []),
            (k.TerminateProcess, W.BOOL, [W.HANDLE, W.UINT]),
            (k.SetPriorityClass, W.BOOL, [W.HANDLE, W.DWORD]),
            (k.GetProcessTimes, W.BOOL, [W.HANDLE] + [ctypes.c_void_p] * 4),
            (k.WaitForMultipleObjects, W.DWORD, [W.DWORD, ctypes.c_void_p, W.BOOL, W.DWORD])):
        f.restype, f.argtypes = res, args
    S["u"] = u = ctypes.WinDLL("user32", use_last_error=True)
    S["dwm"] = d = ctypes.WinDLL("dwmapi")
    P = ctypes.c_void_p
    for f, res, args in (
            (u.SetWindowsHookExW, P, [ctypes.c_int, P, P, W.DWORD]),
            (u.UnhookWindowsHookEx, W.BOOL, [P]),
            (u.CallNextHookEx, ctypes.c_ssize_t, [P, ctypes.c_int, W.WPARAM, W.LPARAM]),
            (u.EnumWindows, W.BOOL, [P, W.LPARAM]),
            (u.GetWindowThreadProcessId, W.DWORD, [W.HWND, P]),
            (u.IsWindowVisible, W.BOOL, [W.HWND]),
            (u.IsWindow, W.BOOL, [W.HWND]),
            (u.IsWindowEnabled, W.BOOL, [W.HWND]),
            (u.GetWindow, W.HWND, [W.HWND, W.UINT]),
            (u.GetForegroundWindow, W.HWND, []),
            (u.GetShellWindow, W.HWND, []),
            (u.IsIconic, W.BOOL, [W.HWND]),
            (u.ShowWindowAsync, W.BOOL, [W.HWND, ctypes.c_int]),
            (u.GetWindowLongW, ctypes.c_long, [W.HWND, ctypes.c_int]),
            (u.GetClassNameW, ctypes.c_int, [W.HWND, W.LPWSTR, ctypes.c_int]),
            (u.GetWindowTextW, ctypes.c_int, [W.HWND, W.LPWSTR, ctypes.c_int]),
            (d.DwmGetWindowAttribute, ctypes.c_long, [W.HWND, W.DWORD, P, W.DWORD]),
            (u.SetForegroundWindow, W.BOOL, [W.HWND]),
            (u.BringWindowToTop, W.BOOL, [W.HWND]),
            (d.DwmSetWindowAttribute, ctypes.c_long, [W.HWND, W.DWORD, P, W.DWORD])):
        f.restype, f.argtypes = res, args
    return k


def _born(k, h):
    t = [ctypes.c_ulonglong() for _ in range(4)]
    return t[0].value / 1e7 - 11644473600.0 if k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]) else None


def _cloak(hwnd, on):
    v = ctypes.c_int(1 if on else 0)
    return S["dwm"].DwmSetWindowAttribute(hwnd, CLOAK, ctypes.byref(v), 4) == 0


def _die(why):
    """設定を保存せずに終わる。os._exit は DLL の後始末で固まる事があるため、自分自身を終わらせる。"""
    with _lock:
        if S["released"]:
            return                       # もう人の Maya。絶対に終わらせない
        _log("終わる: %s" % why)
        k = S["k"]
        k.TerminateProcess(k.GetCurrentProcess(), 0)


# ---------------------------------------------------------------- 窓を見せない
HOOK = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, W.WPARAM, W.LPARAM)
ENUM = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


def _hide(h):
    """1 つの窓を見えなくする。出た後は何もしない。"""
    with _lock:
        if S["released"] or S["cloaked"].get(h):
            return
        S["cloaked"][h] = ok = _cloak(h, True)
        if ok:
            S["late"] += bool(S["u"].IsWindowVisible(h))     # 見える前に隠せなかった数（記録用）
            S["pending"].discard(h)
        elif S["u"].IsWindow(h):
            S["pending"].add(h)          # 作っている最中はまだ隠せない。作り終わった直後にやり直す
        else:
            S["pending"].discard(h)
            S["cloaked"].pop(h, None)


def _retry():
    for h in list(S["pending"]):
        _hide(h)


def _install_hook():
    """メインスレッドの窓が作られる時・前に出ようとする時に、Windows から直接呼ばれる。"""
    u = S["u"]

    def proc(code, wp, lp):
        try:
            if code >= 0 and not S["released"]:
                if S["pending"]:
                    _retry()
                if code == 3:                                   # HCBT_CREATEWND
                    cs = ctypes.c_void_p.from_address(lp).value
                    parent = ctypes.c_ssize_t.from_address(cs + 24).value
                    if not ctypes.c_uint32.from_address(cs + 48).value & 0x40000000 and parent != -3:   # 子の窓ではない
                        _hide(wp)
                        _created.set()
                elif code == 5:                                 # HCBT_ACTIVATE: 見張りにすぐ返させる
                    _hide(wp)
                    S["act_at"] = time.time()
                    _acted.set()
                    if S["deny"]:                               # 断ると、前面の窓が無い状態になる事がある
                        return 1
        except Exception:
            pass
        return u.CallNextHookEx(None, code, wp, lp)
    S["proc"] = f = HOOK(proc)
    S["hook"] = u.SetWindowsHookExW(5, ctypes.cast(f, ctypes.c_void_p), None, threading.get_native_id())
    if not S["hook"]:
        _log("hook: %d" % ctypes.get_last_error())


def _windows():
    """この Maya の、画面に出す事になっている窓。"""
    u, out, pid, q = S["u"], [], os.getpid(), W.DWORD()

    def cb(h, _l):
        u.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid and u.IsWindowVisible(h):
            out.append(h)
        return True
    u.EnumWindows(ctypes.cast(ENUM(cb), ctypes.c_void_p), 0)
    return out


class _Taskbar:
    """タスクバーのボタン。隠した窓にもボタンは出るため、待つ間は外す。使うスレッドごとに作る。"""

    def __init__(self):
        o, self.p = ctypes.WinDLL("ole32"), ctypes.c_void_p()
        o.CoInitializeEx(None, 0)
        g = [(ctypes.c_ubyte * 16)() for _ in range(2)]
        for x, t in zip(g, ("{56FDF344-FD6D-11D0-958A-006097C9A090}", "{56FDF342-FD6D-11D0-958A-006097C9A090}")):
            o.CLSIDFromString(ctypes.c_wchar_p(t), x)
        if o.CoCreateInstance(g[0], None, 1, g[1], ctypes.byref(self.p)) or not self.p:
            raise OSError("ITaskbarList")
        self._call(3)

    def _call(self, n, *h):
        table = ctypes.cast(ctypes.cast(self.p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *([W.HWND] * len(h)))(table[n])(self.p, *h)

    def add(self, h):
        self._call(4, h)

    def remove(self, h):
        self._call(5, h)


def _text(h):
    b = ctypes.create_unicode_buffer(80)
    S["u"].GetWindowTextW(h, b, 80)
    return b.value


def _class(h):
    b = ctypes.create_unicode_buffer(80)
    S["u"].GetClassNameW(h, b, 80)
    return b.value


def _waiting():
    """人の返事を待つ窓。ただ開いているだけの窓（スクリプト エディターなど）は数えない。

    確認の窓が出ている間、Qt はほかの窓を操作できなくする。その時に操作できる窓と、Windows 標準の確認の窓を返す。
    """
    u, box, live, modal = S["u"], [], [], []

    def cb(h, _l):
        if _owner(h) == os.getpid():
            c, on = _class(h), u.IsWindowEnabled(h)
            if not on and c.startswith("Qt"):
                modal.append(h)
            elif on and u.IsWindowVisible(h) and not _text(h).startswith("Maya-"):
                (box if c == "#32770" else live).append(h)
        return True
    u.EnumWindows(ctypes.cast(ENUM(cb), ctypes.c_void_p), 0)
    return box + (live if modal else [])


def _owner(h):
    q = W.DWORD()
    return q.value if h and S["u"].GetWindowThreadProcessId(h, ctypes.byref(q)) else 0


def _below():
    """使っていたアプリの窓が分からない時の返し先。重なりの上から見て、最初の普通の窓。"""
    u, v, found = S["u"], ctypes.c_int(0), []

    def cb(h, _l):
        if _owner(h) == os.getpid() or not u.IsWindowVisible(h) or u.IsIconic(h) or not _text(h):
            return True
        S["dwm"].DwmGetWindowAttribute(h, 14, ctypes.byref(v), 4)
        if v.value or u.GetWindowLongW(h, -20) & 0x08000080:      # 隠れた窓・道具の窓・前面にならない窓
            return True
        found.append(h)
        return False
    u.EnumWindows(ctypes.cast(ENUM(cb), ctypes.c_void_p), 0)
    return found[0] if found else u.GetShellWindow()


def _front_step(f, now):
    """前面を 1 回見て、この Maya が取っていたら、直前に使っていた窓へ返す。

    「取った」には、前面の窓が無い状態も含める。前面の入力先がこの Maya のスレッドへ移ったのに、
    有効な窓が無い時にそうなり、どの窓にも文字が入らない。この Maya が窓を有効にしようとした直後の物だけを数える。
    """
    u = S["u"]
    h = u.GetForegroundWindow()
    who = _owner(h)
    if who and who != os.getpid():
        if f["since"]:
            _log("前面を返した: %.3f 秒（窓なし %s、頼んだ回数 %d）" % (now - f["since"], f["null"], f["tries"]))
        f.update(prev=h, since=0.0, null=False, tries=0, next=0.0, null_at=0.0)   # 人が窓を替えたら、返す先も替わる
        return
    if not who:
        f["null_at"] = f["null_at"] or now
        if not f["since"] and (f["null_at"] - S["act_at"] > 1.0 or now - f["null_at"] < 0.02):
            return                       # ほかのアプリの切り替えの途中など。手を出さない
        f["null"] = True
    f["since"] = f["since"] or now
    if now < f["next"]:
        return
    to = f["prev"]
    if not (to and u.IsWindow(to) and u.IsWindowVisible(to) and not u.IsIconic(to)):
        to = _below()
    with _lock:
        if S["released"]:
            return
        u.SetForegroundWindow(to)
    f["tries"] += 1
    f["next"] = now + (0.05 if f["tries"] < 3 else 1.0)      # 断られ続ける時に、タスクバーを点滅させない


def _watch_front():
    f = {"prev": 0, "since": 0.0, "null": False, "tries": 0, "next": 0.0, "null_at": 0.0}
    while not S["released"]:
        _acted.clear()
        now = time.time()
        try:
            _front_step(f, now)
        except Exception as e:
            _log("front: %r" % (e,))
        _acted.wait(0.002 if f["since"] or now - S["act_at"] < 0.5 else 0.05 if S["ready"] or S["told"] else 0.01)


def _guard():
    """ほかのスレッドが出す窓（起動画面など）と、作る時に隠せなかった窓を拾う。"""
    try:
        bar = _Taskbar()
    except Exception as e:
        bar = _log("taskbar: %r" % (e,))
    tick, last = 0.0, []
    while not S["released"]:
        _created.clear()
        now = _windows()
        for h in now:
            _hide(h)
            if _text(h).startswith("Maya-"):     # 起動画面。隠しただけでは前面に残る
                S["u"].ShowWindowAsync(h, 0)
        if bar and (now != last or time.time() - tick > 1.0):    # ボタンは窓が出た少し後に付く
            tick, last = time.time(), now
            for h in now:
                bar.remove(h)
        end = time.time() + 0.05
        while S["pending"] and time.time() < end and not S["released"]:
            _retry()
            time.sleep(0.001)
        _created.wait(0.1 if S["ready"] else 0.02)


def _main_window():
    """本体の窓の番号。本体の 1 つだけを、Maya の決まりの方法で取る。"""
    from maya import OpenMayaUI
    p = OpenMayaUI.MQtUtil.mainWindow()
    try:
        from PySide6 import QtWidgets
        from shiboken6 import wrapInstance
    except ImportError:
        from PySide2 import QtWidgets
        from shiboken2 import wrapInstance
    return int(wrapInstance(int(p), QtWidgets.QWidget).winId()) if p else 0


def _front():
    h = S["main"]
    if not h:                            # 準備の途中。返事を待つ窓があれば、それを前に出す
        named = _waiting() or [w for w in _windows() if _text(w)]
        h = named[0] if named else 0
    if h:
        S["u"].BringWindowToTop(h)
        S["u"].SetForegroundWindow(h)


# ---------------------------------------------------------------- 番号の取り合いを避ける
def _hold_ports(cmds):
    """待機中に commandPort を先取りしない。Python からの「開く」だけを預かり、出た時に開く。"""
    real = cmds.commandPort

    def commandPort(*a, **kw):
        if kw.get("q") or kw.get("query") or kw.get("cl") or kw.get("close") or S["released"]:
            return real(*a, **kw)
        S["ports"].append((a, kw))
        return None
    S["real_port"] = real
    cmds.commandPort = commandPort


def _release_ports(cmds):
    cmds.commandPort = S["real_port"]


def _pause_plsmcp():
    """PLsMayaMCP の待受（人の Maya は 7890）を、待機中の Maya が持たないようにする。"""
    m = sys.modules.get("plsmcp_maya")
    lst = getattr(m, "_listener", None)
    if lst is not None and getattr(lst, "running", False) and not getattr(lst, "dedicated", False):
        m.stop()
        S["on_show"].append(m.start)


# ---------------------------------------------------------------- 読み込んだ物の印
def _mark(kind, path):
    try:
        if kind == "d":
            return hashlib.md5("\n".join(sorted(os.listdir(path))).encode("utf-8", "replace")).hexdigest()
        if kind == "h":
            with open(path, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        s = os.stat(path)
        return "%d:%d" % (s.st_mtime_ns, s.st_size)
    except OSError:
        return "-"


def _local(path):
    d = os.path.splitdrive(path)[0]
    return len(d) == 2 and ctypes.WinDLL("kernel32").GetDriveTypeW(d + "\\") != 4      # 4 = ネットワーク


def _marks(cmds):
    root = os.path.normcase(os.path.abspath(os.environ.get("MAYA_LOCATION") or os.path.dirname(os.path.dirname(sys.executable))))
    out, seen = [], set()

    def add(kind, path):
        path = os.path.abspath(path)
        key = (kind, os.path.normcase(path))
        if key in seen or key[1].startswith(root + os.sep) or not _local(path):
            return
        seen.add(key)
        out.append([kind, path, _mark(kind, path)])
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if isinstance(f, str) and os.path.isabs(f):
            add("s", f)
    for n in cmds.pluginInfo(q=True, listPlugins=True) or []:
        try:
            add("s", cmds.pluginInfo(n, q=True, path=True))
        except Exception:
            pass
    for d in (os.environ.get("MAYA_MODULE_PATH") or "").split(os.pathsep):
        if d and os.path.isdir(d):
            add("d", d)
            if _local(os.path.abspath(d)):
                for n in os.listdir(d):
                    if n.lower().endswith((".mod", ".module")):
                        add("s", os.path.join(d, n))
    for d in (os.environ.get("MAYA_SCRIPT_PATH") or "").split(os.pathsep) + list(sys.path):
        if d and os.path.isabs(d):
            add("s", os.path.join(d, "userSetup.mel"))
            add("s", os.path.join(d, "userSetup.py"))
    prefs = os.path.abspath(cmds.internalVar(userPrefDir=True))
    add("h", os.path.join(cmds.internalVar(userAppDir=True), "Maya.env"))
    add("h", os.path.join(os.path.dirname(prefs), "Maya.env"))
    for d in (prefs, os.path.join(prefs, "shelves"), os.path.join(prefs, "hotkeys"), os.path.join(prefs, "workspaces")):
        if os.path.isdir(d):
            for n in os.listdir(d):
                if n.lower().endswith((".mel", ".mhk", ".json", ".xml")):
                    add("h", os.path.join(d, n))
    return out


# ---------------------------------------------------------------- 進行
def on_show(fn):
    """前に出た時に 1 回だけ呼ぶ物を足す（MFM の bridge など）。"""
    S["on_show"].append(fn)


def start():
    env = {k: os.environ.pop(k, "") for k in ENV}        # 子や、出た後の Maya に残さない
    if not env["PLSSTANDBY_ID"] or sys.modules.get("__plsstandby__"):
        return False
    import types
    from maya import cmds
    S["id"], S["base"] = env["PLSSTANDBY_ID"], env["PLSSTANDBY_BASE"]
    S["deny"] = env["PLSSTANDBY_FRONT"] == "deny"
    S["k"] = k = _dll()
    sys.modules["__plsstandby__"] = mod = types.ModuleType("__plsstandby__")
    mod.on_show, mod.state = on_show, S                  # ほかのツールが「待機中か」を見る口
    _write("boot", {"pid": os.getpid(), "created": _born(k, k.GetCurrentProcess()), "time": time.time()})
    _step("loading")
    _hold_ports(cmds)
    _install_hook()
    threading.Thread(target=_guard, name="plsstandby.guard", daemon=True).start()
    threading.Thread(target=_watch_front, name="plsstandby.front", daemon=True).start()
    threading.Thread(target=_wait, args=(env["PLSSTANDBY_PARENT"],), name="plsstandby", daemon=True).start()
    cmds.evalDeferred(_settle, lowestPriority=True)
    return True


def _asked():
    return os.path.isfile(_p("req"))


def _wait(parent):
    k = S["k"]
    try:
        show = k.OpenEventW(0x00100000, False, "Local\\plsstandby.%s.show" % S["id"])
        quit_ = k.OpenEventW(0x00100000, False, "Local\\plsstandby.%s.retire" % S["id"])
        pid, _s, born = parent.partition(":")
        ph = k.OpenProcess(0x00100000 | 0x1000, False, int(pid or 0))
        ok = ph and abs((_born(k, ph) or 0) - float(born or 0)) < 0.01
        if show and quit_ and ok:
            got = k.WaitForMultipleObjects(3, (W.HANDLE * 3)(show, quit_, ph), False, 0xFFFFFFFF)
            asked = got == 0 or (got == 2 and _asked())   # 頼んだ直後に呼び出し元が消えた時も、依頼が勝つ
        else:
            got, asked = 2, _asked()
    except Exception as e:
        _log("wait: %r" % (e,))
        got, asked = 2, _asked()
    if not asked:
        return _die("合図" if got == 1 else "呼び出し元が無い")
    _release()


def _release():
    """人の Maya になる。準備の途中でも、ここで窓を出して続きを見せる。"""
    k = S["k"]
    with _lock:
        S["released"] = True
        k.SetPriorityClass(k.GetCurrentProcess(), 0x20)
        for h in list(S["cloaked"]):
            _cloak(h, False)
        ready = S["ready"]
    try:
        bar = _Taskbar()
        for h in _windows():
            if not S["u"].GetWindow(h, 4):       # 持ち主のある窓（フロートのパネルなど）には付けない
                bar.add(h)
    except Exception as e:
        _log("taskbar: %r" % (e,))
    _front()
    _write("shown", {"pid": os.getpid(), "time": time.time(), "ready": ready})
    _log("前に出た（%s）" % ("準備済み" if ready else "準備の途中"))
    if ready:
        import maya.utils
        maya.utils.executeDeferred(_finish)


def _settle():
    """本体の窓が出て、起動後に回る処理（各ツールの読み込み）が落ち着くまで待つ。"""
    from maya import cmds
    try:
        now = (cmds.window("MayaWindow", q=True, visible=True), len(sys.modules),
               tuple(cmds.pluginInfo(q=True, listPlugins=True) or ()))
    except Exception:
        now = (True,)
    S["calm"] = S["calm"] + 1 if now[0] and now == S.get("last") else 0
    S["last"] = now
    if S["calm"] >= 3:
        return _ready()
    _step("settling" if now[0] else "window")
    if now != S.get("still"):
        if S["told"]:                    # 誰かが答えた、または自分で進んだ
            S["told"] = False
            try:
                os.remove(_p("blocked"))
            except OSError:
                pass
        S["still"], S["still_at"], S["still_n"] = now, time.time(), 0
    S["still_n"] += 1                    # ほかの処理で長く止まった時と分けるため、続けて見た回数も条件にする
    names = [_text(h) or _class(h) for h in _waiting()] if S["still_n"] > 40 else []
    if names and not now[0] and time.time() - S["still_at"] > 30 and not S["told"]:
        S["told"] = True                 # 本体の窓が出ないまま何も進まない。案内などの窓が返事を待っている
        _log("返事を待つ窓で止まった: %s" % names)
        _write("blocked", {"windows": names})

    def later():
        import maya.utils
        time.sleep(0.3)
        maya.utils.executeDeferred(_settle)
    threading.Thread(target=later, name="plsstandby.settle", daemon=True).start()


def _ready():
    from maya import cmds
    try:
        _pause_plsmcp()
    except Exception as e:
        _log("plsmcp: %r" % (e,))
    try:
        S["main"] = _main_window()
    except Exception as e:
        _log("main: %r" % (e,))
    marks = []
    if not S["released"]:
        try:
            marks = _marks(cmds)
        except Exception as e:
            _log("marks: %r" % (e,))
            marks = None
    with _lock:
        S["ready"] = True
        released = S["released"]
    _write("ready", {"pid": os.getpid(), "time": time.time(), "sec": round(time.time() - S["t0"], 1),
                     "hwnd": S["main"], "late": S["late"], "marks": marks, "version": str(cmds.about(version=True))})
    if released:
        _finish()


def _finish():
    """メインスレッドで 1 回だけ。窓の後始末をして、預かった依頼を行う。"""
    with _lock:
        if S["done"]:
            return
        S["done"] = True
    from maya import cmds
    if S["hook"]:
        S["u"].UnhookWindowsHookEx(S["hook"])
        S["hook"] = None
    _front()
    _release_ports(cmds)
    try:                                 # 呼び出し元の取り消しと競っても、どちらか一方だけが勝つ
        os.replace(_p("req"), _p("taken"))
        with open(_p("taken"), encoding="utf-8") as f:
            req = json.load(f)
    except (OSError, ValueError):
        req = None
    if req and req.get("port"):
        try:
            cmds.commandPort(name=":%d" % int(req["port"]), sourceType="python")
        except Exception as e:
            _log("port %s: %r" % (req["port"], e))
    for a, kw in S["ports"]:
        try:
            cmds.commandPort(*a, **kw)
        except Exception as e:
            _log("port: %r" % (e,))      # 使用中の番号。普通に 2 つ目を起動した時と同じ
    for fn in S["on_show"]:
        try:
            fn()
        except Exception as e:
            _log("on_show: %r" % (e,))
    if req is None:
        return
    res = {"ok": True, "error": "", "pid": os.getpid()}
    try:
        if req.get("python"):
            exec(compile(req["python"], "<plsstandby>", "exec"), {"__name__": "__plsstandby_request__"})
        elif req.get("file"):
            cmds.file(req["file"], open=True, force=True)
    except Exception as e:
        res.update(ok=False, error=str(e) or repr(e))
    res["time"] = time.time()
    _write("result", res)
    _log("依頼: %s" % ("済み" if res["ok"] else "失敗 " + res["error"]))


if __name__ != "plsstandby.agent":
    start()
