# -*- coding: utf-8 -*-
"""送り先の Maya・Blender を «番号» ではなく «その番号を開いているプロセス» で見分ける（2026-12-26）。

番号だけで覚えると、前につないだ相手が閉じた後に同じ番号を開いた別の相手へ、選んでいないのに
«開く» や «保存» が届く。who = (pid, 起動時刻) まで合う時だけ同じ相手とみなす。
番号の持ち主は OS の表から読む。相手には何も送らない。"""
import sys

from core.diag import swallow as _swallow

KEY = "maya_command_target"          # 設定に残す [番号, pid, 起動時刻]
BL_KEY = "blender_command_target"
CHOSEN = set()                       # この Manager で選んだ・起動した相手の who


def born(pid):
    """プロセスの起動時刻（Windows の 100ns 単位）。無い・読めない時は 0。"""
    if not pid or sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes as wt
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
        k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return 0
        try:
            t = [wt.FILETIME() for _ in range(4)]
            code = wt.DWORD(0)
            if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:     # STILL_ACTIVE
                return 0
            if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
                return 0
            return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
        finally:
            k.CloseHandle(h)
    except Exception as _e:
        _swallow(_e, "core/dcc_target.py born")
        return 0


def who_of(pid):
    """動いているプロセスの who。もう無ければ None。"""
    b = born(pid)
    return (int(pid), b) if b else None


def owner(port):
    """その番号を開いているプロセスの who。誰も開いていない・分からない時は None。"""
    from core import maya_bridge as mb
    table, port = mb.listening_ports(), int(port or 0)
    pid = (table or {}).get(port)
    if not pid and sys.platform != "win32" and (table is None or port in table):
        return (0, port)                  # 持ち主を調べられない OS では、番号だけで見分ける
    return who_of(pid)


def _range(app):
    if app == "blender":
        from core import blender_bridge as b
    else:
        from core import maya_bridge as b
    return b.PORT_RANGE


def ports_of(pid, app="maya"):
    """そのプロセスが開いている連携用の番号。"""
    from core import maya_bridge as mb
    table = mb.listening_ports() or {}
    return [p for p in _range(app) if table.get(p) == int(pid or 0)]


def running(app="maya"):
    """連携用の番号を開いているプロセス {番号: who}。"""
    from core import maya_bridge as mb
    table = mb.listening_ports() or {}
    found = {p: owner(p) for p in _range(app) if p in table}
    return {p: w for p, w in found.items() if w}


def load(settings, app="maya"):
    """前回つないだ相手。まだ同じ相手が動いている時だけ (番号, who)。"""
    try:
        port, pid, b = (int(x) for x in settings.get(BL_KEY if app == "blender" else KEY) or ())
    except (TypeError, ValueError):
        return None
    return (port, (pid, b)) if b and owner(port) == (pid, b) else None


def save(settings, port, who, app="maya"):
    settings.set("%s_command_port" % app, int(port), save=False)
    settings.set(BL_KEY if app == "blender" else KEY, [int(port), int(who[0]), int(who[1])] if who else [], save=False)
