# -*- coding: utf-8 -*-
"""外のプロセスを起動する共通の入口（2026-12-26）。

配布版（PyInstaller の 1 ファイル exe）は、起動時に «DLL を探す場所»
（SetDllDirectoryW）を自分の展開先（%TEMP%\\_MEIxxxx）へ向ける。この設定は
**子プロセスへ引き継がれる**。環境変数から展開先を外しても残るため、Manager から
起動した Maya 2027 が展開先の VCRUNTIME140.dll を読み込んで掴み続け、Manager を
閉じる時に «Failed to remove temporary directory: …\\_MEIxxxx» が出ていた
（実機 2026-12-26。Maya の読み込み済みモジュールで確認）。

ここを通した起動は、その瞬間だけ «DLL を探す場所» を既定に戻す:

    popen(cmd, ...)       subprocess.Popen と同じ
    run(cmd, ...)         subprocess.run と同じ（戻すのは起動の瞬間だけ。終了は待たせない）
    with external_launch(): ShellExecute・QDesktopServices など、上の 2 つを通せない起動

設定はプロセスに 1 つなので、複数のスレッドが重なって起動する時は «最初の 1 つが戻し、
最後の 1 つが元へ» とする。鍵は数を数える間だけ握り、起動そのものは待たせない
（ShellExecute が長く掛かっても、他のスレッドや UI を止めない）。
Windows の配布版以外（開発版・mayapy・Maya の中・他の OS）では何もしない。

Qt は使わない。
"""
import contextlib
import os
import subprocess
import sys
import threading

from core.diag import swallow as _swallow

_lock = threading.Lock()
_depth = 0
_saved = None


def _active() -> bool:
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetDllDirectoryW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
    k.GetDllDirectoryW.restype = wintypes.DWORD
    k.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
    k.SetDllDirectoryW.restype = wintypes.BOOL
    return k


def get_dll_directory() -> str:
    """今の «DLL を探す場所»。設定されていなければ空。"""
    import ctypes
    k = _kernel32()
    n = k.GetDllDirectoryW(0, None)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    k.GetDllDirectoryW(n + 1, buf)
    return buf.value


def _set_dll_directory(value) -> None:
    import ctypes
    if not _kernel32().SetDllDirectoryW(value):
        raise ctypes.WinError(ctypes.get_last_error())


def _enter() -> None:
    global _depth, _saved
    with _lock:
        if _depth == 0:
            _saved = None
            try:
                cur = get_dll_directory()
                if cur:
                    _set_dll_directory(None)
                    _saved = cur
            except Exception as _e:
                _swallow(_e, "core/child_launch.py _enter")
        _depth += 1


def _leave() -> None:
    global _depth, _saved
    with _lock:
        _depth -= 1
        if _depth == 0 and _saved:
            try:
                _set_dll_directory(_saved)
            except Exception as _e:
                _swallow(_e, "core/child_launch.py _leave")
            _saved = None


@contextlib.contextmanager
def external_launch():
    """この中で起動したプロセスへ «DLL を探す場所» を渡さない。例外の時も必ず元へ戻す。"""
    if not _active():
        yield
        return
    _enter()
    try:
        yield
    finally:
        _leave()


def popen(cmd, **kwargs):
    """subprocess.Popen と同じ。起動の瞬間だけ «DLL を探す場所» を既定に戻す。"""
    with external_launch():
        return subprocess.Popen(cmd, **kwargs)


def run(cmd, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """subprocess.run と同じ。終了を待つ間は «DLL を探す場所» を元に戻しておく。"""
    if input is not None:
        kwargs["stdin"] = subprocess.PIPE
    if capture_output:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    with popen(cmd, **kwargs) as p:
        try:
            out, err = p.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            p.kill()
            if os.name == "nt":
                e.stdout, e.stderr = p.communicate()
            else:
                p.wait()
            raise
        except BaseException:
            p.kill()
            raise
        rc = p.poll()
    if check and rc:
        raise subprocess.CalledProcessError(rc, cmd, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, rc, out, err)


def independent_env(env=None) -> dict:
    """自分自身の exe を «別の 1 本» として起動する時の環境変数。

    配布版の exe は、自分の子として起動されると親の展開先を使い回す。親が先に終わると
    展開先が消え、子は «Failed to start embedded python interpreter!» などで起動できない。
    PYINSTALLER_RESET_ENVIRONMENT=1 で、自分用の展開先を作らせる。"""
    env = dict(os.environ if env is None else env)
    if not getattr(sys, "frozen", False):
        return env
    try:
        from core.maya_version import strip_frozen_env
        env = strip_frozen_env(env)
    except Exception as _e:
        _swallow(_e, "core/child_launch.py independent_env")
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def commit_free_text() -> str:
    """残りコミット（あと何 GB 確保できるか）。«12.3 GB» の形。分からなければ «不明»。"""
    if os.name != "nt":
        return "不明"
    try:
        import ctypes

        class _MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in (
                    "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                    "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

        m = _MEM()
        m.dwLength = ctypes.sizeof(m)
        if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
            return "不明"
        return "%.1f GB" % (m.ullAvailPageFile / float(1 << 30))
    except Exception as _e:
        _swallow(_e, "core/child_launch.py commit_free_text")
        return "不明"
