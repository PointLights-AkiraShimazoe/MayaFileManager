# -*- coding: utf-8 -*-
"""Windows の呼び出し（ctypes だけ）。試験では同じ関数を持つ偽物に差し替える。"""
import ctypes
import hashlib
import os
import time
from ctypes import wintypes as W

SYNCHRONIZE, QUERY, TERMINATE = 0x00100000, 0x1000, 0x0001
EVENT_MODIFY = 0x0002
VEIL = 0x00080000 | 0x08000000                 # WS_EX_LAYERED | WS_EX_NOACTIVATE
EPOCH = 11644473600.0

# 共有の windll の定義を書き換えないよう、自分専用に読む
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_u = ctypes.WinDLL("user32", use_last_error=True)
P = ctypes.c_void_p


def _sig(f, res, *args):
    f.restype, f.argtypes = res, list(args)


_sig(_k.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_sig(_k.CloseHandle, W.BOOL, W.HANDLE)
_sig(_k.TerminateProcess, W.BOOL, W.HANDLE, W.UINT)
_sig(_k.WaitForSingleObject, W.DWORD, W.HANDLE, W.DWORD)
_sig(_k.GetProcessTimes, W.BOOL, W.HANDLE, P, P, P, P)
_sig(_k.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, P, P)
_sig(_k.K32GetProcessMemoryInfo, W.BOOL, W.HANDLE, P, W.DWORD)
_sig(_k.CreateEventW, W.HANDLE, P, W.BOOL, W.BOOL, W.LPCWSTR)
_sig(_k.SetEvent, W.BOOL, W.HANDLE)
_sig(_k.CreateMutexW, W.HANDLE, P, W.BOOL, W.LPCWSTR)
_sig(_k.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD)
_sig(_k.Process32FirstW, W.BOOL, W.HANDLE, P)
_sig(_k.Process32NextW, W.BOOL, W.HANDLE, P)
_sig(_k.GlobalMemoryStatusEx, W.BOOL, P)
_sig(_u.AllowSetForegroundWindow, W.BOOL, W.DWORD)
_sig(_u.SetForegroundWindow, W.BOOL, W.HWND)
_sig(_u.IsWindow, W.BOOL, W.HWND)
_sig(_u.IsWindowVisible, W.BOOL, W.HWND)
_sig(_u.IsWindowEnabled, W.BOOL, W.HWND)
_sig(_u.ShowWindowAsync, W.BOOL, W.HWND, ctypes.c_int)
_sig(_u.GetWindowTextW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
_sig(_u.GetForegroundWindow, W.HWND)
_sig(_u.LockSetForegroundWindow, W.BOOL, W.UINT)
_sig(_u.GetClassNameW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
_sig(_u.GetWindowLongPtrW, ctypes.c_ssize_t, W.HWND, ctypes.c_int)
_sig(_u.SetWindowLongPtrW, ctypes.c_ssize_t, W.HWND, ctypes.c_int, ctypes.c_ssize_t)
_sig(_u.SetLayeredWindowAttributes, W.BOOL, W.HWND, W.DWORD, ctypes.c_ubyte, W.DWORD)
_sig(_u.GetWindowThreadProcessId, W.DWORD, W.HWND, P)
_sig(_u.SendMessageTimeoutW, P, W.HWND, W.UINT, P, P, W.UINT, W.UINT, P)
_ENUM = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_sig(_u.EnumWindows, W.BOOL, _ENUM, W.LPARAM)
_MON = ctypes.WINFUNCTYPE(W.BOOL, P, P, ctypes.POINTER(W.RECT), W.LPARAM)
_sig(_u.EnumDisplayMonitors, W.BOOL, P, P, _MON, W.LPARAM)


class _PE(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("pid", W.DWORD), ("heap", ctypes.c_size_t),
                ("module", W.DWORD), ("threads", W.DWORD), ("ppid", W.DWORD), ("pri", W.LONG),
                ("flags", W.DWORD), ("exe", ctypes.c_wchar * 260)]


class _MEM(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("faults", W.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile", "private")]


class _GMS(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("load", W.DWORD)] + [(n, ctypes.c_ulonglong) for n in (
        "phys", "phys_free", "commit", "commit_free", "virt", "virt_free", "ext")]


# ---------------------------------------------------------------- プロセス
def _times(h):
    t = [ctypes.c_ulonglong() for _ in range(4)]
    if not _k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
        return None
    return t[0].value / 1e7 - EPOCH, (t[2].value + t[3].value) / 1e7


def _image(h):
    buf, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
    return buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""


def created(pid):
    """起動した時刻（秒）。無い・読めない時は None。"""
    h = _k.OpenProcess(QUERY, False, int(pid))
    if not h:
        return None
    try:
        t = _times(h)
        return t[0] if t else None
    finally:
        _k.CloseHandle(h)


def _same(a, b):
    return a is not None and b is not None and abs(a - b) < 0.01


def alive(pid, born):
    """番号と起動時刻の両方が合い、まだ終わっていない時だけ True。"""
    h = _k.OpenProcess(QUERY | SYNCHRONIZE, False, int(pid))
    if not h:
        return False
    try:
        t = _times(h)
        return bool(t) and _same(t[0], born) and _k.WaitForSingleObject(h, 0) != 0
    finally:
        _k.CloseHandle(h)


def kill(pid, born):
    """同じハンドルで起動時刻を確かめてから終わらせる（番号の使い回しを取り違えない）。"""
    h = _k.OpenProcess(QUERY | TERMINATE, False, int(pid))
    if not h:
        return False
    try:
        t = _times(h)
        return bool(t) and _same(t[0], born) and bool(_k.TerminateProcess(h, 1))
    finally:
        _k.CloseHandle(h)


def leftovers(pid, born, bin_dir):
    """その Maya の子のうち、クラッシュ報告と、Maya の bin にある補助プログラムだけ。[(pid, 起動時刻)]

    Autodesk の共有サービスなど、ほかの Maya も使う物は含めない。maya.exe も含めない。
    """
    snap = _k.CreateToolhelp32Snapshot(2, 0)
    if not snap or snap == P(-1).value:
        return []
    kids, e = [], _PE()
    e.dwSize = ctypes.sizeof(_PE)
    try:
        ok = _k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.ppid == pid:
                kids.append((e.pid, e.exe.lower()))
            ok = _k.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k.CloseHandle(snap)
    out, root = [], os.path.normcase(os.path.abspath(bin_dir)) + os.sep if bin_dir else None
    for p, exe in kids:
        h = _k.OpenProcess(QUERY, False, p)
        if not h:
            continue
        try:
            t, img = _times(h), os.path.normcase(_image(h))
        finally:
            _k.CloseHandle(h)
        if t and born is not None and t[0] >= born and exe != "maya.exe" \
                and (exe == "werfault.exe" or (root and img.startswith(root))):
            out.append((p, t[0]))
    return out


def mayas():
    """動いている maya.exe の番号。人の Maya が閉じた事に気付くためだけに使う。"""
    snap = _k.CreateToolhelp32Snapshot(2, 0)
    out, e = set(), _PE()
    if not snap or snap == P(-1).value:
        return out
    e.dwSize = ctypes.sizeof(_PE)
    try:
        ok = _k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.exe.lower() == "maya.exe":
                out.add(e.pid)
            ok = _k.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k.CloseHandle(snap)
    return out


def load(pid, born):
    """{"ws_mb", "private_mb", "cpu_sec"}。違うプロセスなら None。"""
    h = _k.OpenProcess(QUERY, False, int(pid))
    if not h:
        return None
    try:
        t, m = _times(h), _MEM()
        m.cb = ctypes.sizeof(m)
        if not t or not _same(t[0], born) or not _k.K32GetProcessMemoryInfo(h, ctypes.byref(m), m.cb):
            return None
        return {"ws_mb": m.ws >> 20, "private_mb": m.private >> 20, "cpu_sec": t[1]}
    finally:
        _k.CloseHandle(h)


def commit_mb():
    """(残り, 上限) MB。割り当て可能メモリ。"""
    g = _GMS()
    g.cb = ctypes.sizeof(g)
    _k.GlobalMemoryStatusEx(ctypes.byref(g))
    return g.commit_free >> 20, g.commit >> 20


# ---------------------------------------------------------------- 合図
def event(name):
    return _k.CreateEventW(None, True, False, name) or None      # 手動リセット: 相手が後から開いても残る


def set_event(h):
    return bool(_k.SetEvent(h))


def close(h):
    if h:
        _k.CloseHandle(h)


def mutex(name):
    """最初の 1 つだけがハンドルを得る。ほかが持っていれば None。"""
    ctypes.set_last_error(0)
    h = _k.CreateMutexW(None, False, name)
    if h and ctypes.get_last_error() == 183:
        _k.CloseHandle(h)
        return None
    return h or None


# ---------------------------------------------------------------- 窓
def allow_foreground(pid):
    _u.AllowSetForegroundWindow(int(pid) if pid else 0xFFFFFFFF)


def to_front(hwnd):
    return bool(hwnd and _u.IsWindow(hwnd) and _u.SetForegroundWindow(hwnd))


def hung(hwnd):
    """窓が返事をしない時 True。"""
    if not hwnd or not _u.IsWindow(hwnd):
        return True
    r = ctypes.c_size_t()
    return not _u.SendMessageTimeoutW(hwnd, 0, None, None, 0x0002, 500, ctypes.byref(r))


def _hide(h, done):
    """隠すよう頼む。Maya の手が空くまで効かないため、同じ頼みを溜めない。"""
    if time.monotonic() - done.get(h, 0.0) > 0.25:
        done[h] = time.monotonic()
        _u.ShowWindowAsync(h, 0)


def veil(pid, done):
    """agent が動き出す前の窓（スプラッシュ）を透明にする。出る前の窓にも掛ける。done に番号を足す。"""
    q, b = W.DWORD(), ctypes.create_unicode_buffer(40)

    def cb(h, _l):
        if h not in done:                        # done は {番号: 最後に隠すよう頼んだ時刻}
            _u.GetWindowThreadProcessId(h, ctypes.byref(q))
            if q.value == pid and _u.GetWindowTextW(h, b, 40) and b.value.startswith("Maya-"):   # 本体の窓には触れない
                done[h] = 0.0
                _u.SetWindowLongPtrW(h, -20, _u.GetWindowLongPtrW(h, -20) | VEIL)
                _u.SetLayeredWindowAttributes(h, 0, 0, 2)
        if h in done and _u.IsWindowVisible(h):
            _hide(h, done)                       # 見えないまま前面を取って、入力を奪うのを防ぐ
        return True
    _u.EnumWindows(_ENUM(cb), 0)


def fine_timer(on):
    """短い待ちを正確にする。必ず組で呼ぶ。"""
    m = ctypes.WinDLL("winmm")
    (m.timeBeginPeriod if on else m.timeEndPeriod)(1)


def lock_front(on):
    """使う側のアプリが前面にいる間に起動した Maya は、前面を取る権利を受け継ぐ。起動の間だけ、それを止める。

    自分が前面を変えられない時は失敗するが、その時は起動した Maya にも権利が無い。人が窓を切り替えると自動で解ける。
    """
    return bool(_u.LockSetForegroundWindow(1 if on else 2))


def front():
    return _u.GetForegroundWindow()


def front_state(pid):
    """前面の窓が誰の物か。"none" の間は、どの窓にも文字が入らない。"""
    h, q = _u.GetForegroundWindow(), W.DWORD()
    if not h or not _u.GetWindowThreadProcessId(h, ctypes.byref(q)):
        return "none"
    return "maya" if q.value == pid else "other"


def give_front(hwnd):
    return bool(hwnd and _u.IsWindow(hwnd) and _u.SetForegroundWindow(hwnd))


def drop_front(pid, done):
    """agent が動き出す前に、この Maya の窓が前面を取っていたら隠す。隠した窓の [クラス, 題名]。"""
    h, q = _u.GetForegroundWindow(), W.DWORD()
    if not h or not _u.GetWindowThreadProcessId(h, ctypes.byref(q)) or q.value != pid:
        return None
    a, b = ctypes.create_unicode_buffer(80), ctypes.create_unicode_buffer(80)
    _u.GetClassNameW(h, a, 80)
    _u.GetWindowTextW(h, b, 80)
    _hide(h, done)
    return [a.value, b.value]


def unveil(done):
    """透明にした窓を元へ戻す。"""
    for h in done:
        if _u.IsWindow(h):
            _u.SetLayeredWindowAttributes(h, 0, 255, 2)
            _u.SetWindowLongPtrW(h, -20, _u.GetWindowLongPtrW(h, -20) & ~VEIL)


def titles(pid):
    """見せる事になっている窓の題名（準備が進まない時の記録用）。"""
    out, q, b = [], W.DWORD(), ctypes.create_unicode_buffer(120)

    def cb(h, _l):
        _u.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid and _u.IsWindowVisible(h) and _u.GetWindowTextW(h, b, 120):
            out.append(b.value)
        return True
    _u.EnumWindows(_ENUM(cb), 0)
    return out


def has_main(pid):
    """本体の窓ができているか（隠れていてもよい）。agent は、これより前に動き出すはず。"""
    q, b, out = W.DWORD(), ctypes.create_unicode_buffer(40), []

    def cb(h, _l):
        _u.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid and _u.GetWindowTextW(h, b, 40) and b.value.lower().startswith("autodesk maya"):
            out.append(h)
        return True
    _u.EnumWindows(_ENUM(cb), 0)
    return bool(out)


def waiting(pid):
    """人の返事を待つ窓の題名。スクリプト エディターなど、ただ開いているだけの窓は数えない。

    確認の窓が出ている間、Qt はほかの窓を操作できなくする。その時に操作できる窓と、Windows 標準の確認の窓を数える。
    """
    q, a, b, box, live, modal = W.DWORD(), ctypes.create_unicode_buffer(80), ctypes.create_unicode_buffer(120), [], [], []

    def cb(h, _l):
        _u.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid:
            _u.GetClassNameW(h, a, 80)
            on = _u.IsWindowEnabled(h)
            if not on and a.value.startswith("Qt"):
                modal.append(h)
            elif on and _u.IsWindowVisible(h) and _u.GetWindowTextW(h, b, 120) and not b.value.startswith("Maya-"):
                (box if a.value == "#32770" else live).append(b.value)
        return True
    _u.EnumWindows(_ENUM(cb), 0)
    return box + (live if modal else [])


def screens():
    """モニターの並びと大きさの印。変わったら待機中の Maya を作り直す。"""
    out = []

    def cb(_m, _dc, r, _l):
        c = r.contents
        out.append((c.left, c.top, c.right, c.bottom))
        return True
    _u.EnumDisplayMonitors(None, None, _MON(cb), 0)
    return hashlib.md5(repr(sorted(out)).encode("ascii")).hexdigest()
