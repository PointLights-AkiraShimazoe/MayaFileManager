# -*- coding: utf-8 -*-
"""Windows と同時に開始（2026-12-28）。裏起動のために、窓を出さず通知領域で始める。

登録先は、その人だけの HKCU の Run（管理者の権限は要らない）。名前は 1 つだけで、EXE の場所が変わったら次に開いた時に
書き直す。アンインストールで消すのは build_tools/installer.iss。EXE が無くなっていれば Windows は何もしない。
登録するのは設定と裏起動の両方がオンの間だけ（裏起動がオフなら、通知領域に残る理由が無い）。
"""
import os
import sys
import time

from core import standby as sb
from core.diag import swallow as _swallow

KEY = "start_with_windows"
FLAG = "--tray"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "MayaFileManager"             # installer.iss と同じ名前


def can() -> bool:
    """登録できるのは EXE だけ（ソースから動かしている時は、起動の仕方が決まらない）。"""
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def command() -> str:
    return '"%s" %s' % (os.path.abspath(sys.executable), FLAG)


def registered(reg=None) -> str:
    """今の登録。無ければ ""。"""
    if reg is None:
        import winreg as reg
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN) as k:
            return str(reg.QueryValueEx(k, NAME)[0])
    except OSError:
        return ""


def sync(sm, reg=None):
    """登録を設定に合わせる。オンなら今の EXE の場所で書き、オフなら消す。

    オフの時に消すのは、自分の EXE の登録だけ。確認用の EXE を動かしても、入れてある方の登録は消えない。"""
    if not can():
        return
    if reg is None:
        import winreg as reg
    try:
        want = command() if sm.get(KEY, False) and sm.get(sb.KEY, False) else ""
        now = registered(reg)
        if want and now != want:
            with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN) as k:
                reg.SetValueEx(k, NAME, 0, reg.REG_SZ, want)
        elif not want and now.lower() == command().lower():
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN, 0, reg.KEY_SET_VALUE) as k:
                reg.DeleteValue(k, NAME)
        _drop_check_builds(reg)
    except OSError as _e:
        _swallow(_e, "core/autostart.py sync")


def _drop_check_builds(reg):
    """確認用の EXE が付けた登録（MayaFileManager-0942check4 など）を消す。

    確認用の EXE は使い終わっても登録が残り、Windows の開始のたびに古い EXE が動いてエラーを出していた。"""
    names = []
    with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN) as k:
        while True:
            try:
                names.append(reg.EnumValue(k, len(names))[0])
            except OSError:
                break
    for n in (n for n in names if n.lower().startswith(NAME.lower() + "-")):
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN, 0, reg.KEY_SET_VALUE) as k:
            reg.DeleteValue(k, n)


class Settle:
    """Windows の起動が落ち着いたか。30 秒は必ず待ち、その後 CPU が空いたら（遅くても 5 分で）始める。"""
    MIN, MAX, BUSY = 30.0, 300.0, 0.4

    def __init__(self, times=None):
        self._times, self._t0, self._last = times or _cpu_times, time.monotonic(), None

    def done(self) -> bool:
        """数秒おきに呼ぶ。前に呼んだ時からの CPU の使われ方で見る。"""
        waited, now, last = time.monotonic() - self._t0, self._times(), self._last
        self._last = now
        if waited >= self.MAX:
            return True
        if waited < self.MIN or not last or not now or now[1] <= last[1]:
            return False
        return 1.0 - (now[0] - last[0]) / float(now[1] - last[1]) < self.BUSY


def _cpu_times():
    """(空いていた時間, 全部の時間)。"""
    try:
        import ctypes
        idle, kern, user = (ctypes.c_ulonglong() for _ in range(3))
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        return idle.value, kern.value + user.value       # kern は空いていた時間も含む
    except Exception as _e:
        _swallow(_e, "core/autostart.py _cpu_times")
        return None
