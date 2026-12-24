# -*- coding: utf-8 -*-
"""大きいファイルのコピー中に «何 MB 写したか» を知らせる（r165、ユーザー OK 2026-12-24）。

1 ファイルのコピーは終わるまで «0 / 1・0%» のままで、遅いドライブでは止まって見えた。
`watch(cb)` の中（同じスレッド）で copy_file() を通るコピーは cb(名前, 写した量, 全体) を
呼ぶ。cb が例外を投げれば、そのファイルの途中でも止まる（書きかけは残さない）。

小さいファイル・watch の外では今までどおり shutil.copy2。Windows の大きいファイルは
CopyFileExW（copy2 が内部で使う OS のコピーと同じ系統。属性・日時・代替ストリームも写る）。"""
import contextlib
import os
import shutil
import threading
import time

MIN_BYTES = 8 * 1024 * 1024      # これより小さいファイルは知らせない
INTERVAL = 0.1                   # 知らせる間隔（秒）
_CHUNK = 1024 * 1024
_tls = threading.local()


@contextlib.contextmanager
def watch(cb):
    old = getattr(_tls, "cb", None)
    _tls.cb = cb
    try:
        yield
    finally:
        _tls.cb = old


def copy_file(src, dst, *, follow_symlinks=True):
    """shutil.copy2 の代わり（copytree / move の copy_function にも渡せる）。"""
    src, dst = os.fspath(src), os.fspath(dst)
    cb = getattr(_tls, "cb", None)
    if cb is None or os.path.isdir(dst) or (not follow_symlinks and os.path.islink(src)):
        return shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
    try:
        size = os.stat(src).st_size
    except OSError:
        size = 0
    if size < MIN_BYTES:
        return shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
    name, last = os.path.basename(src), [0.0]

    def tell(done, total):
        now = time.monotonic()
        if done >= total or now - last[0] >= INTERVAL:
            last[0] = now
            cb(name, done, total)
    tell(0, size)
    if os.name == "nt":
        if not _copy_win(src, dst, tell):
            shutil.copy2(src, dst, follow_symlinks=follow_symlinks)
    else:
        _copy_chunks(src, dst, size, tell)
    return dst


def _copy_chunks(src, dst, size, tell):
    if os.path.exists(dst) and os.path.samefile(src, dst):
        raise shutil.SameFileError(dst)
    done = 0
    with open(src, "rb") as fi:
        with open(dst, "wb") as fo:
            try:
                while True:
                    buf = fi.read(_CHUNK)
                    if not buf:
                        break
                    fo.write(buf)
                    done += len(buf)
                    tell(done, max(size, done))
            except BaseException:
                fo.close()
                with contextlib.suppress(OSError):
                    os.unlink(dst)
                raise
    shutil.copystat(src, dst)


def _copy_win(src, dst, tell) -> bool:
    """CopyFileExW。True＝写せた。False＝この方法では写せない（呼び出し側が copy2 で
    やり直し、失敗ならそちらのいつもの例外になる）。tell の例外はここから投げ直す。"""
    import ctypes
    from ctypes import wintypes as w
    LL = ctypes.c_longlong
    PROTO = ctypes.WINFUNCTYPE(w.DWORD, LL, LL, LL, LL, w.DWORD, w.DWORD,
                               w.HANDLE, w.HANDLE, w.LPVOID)
    caught = []

    def _on(total, done, _st, _sd, _n, _why, _hs, _hd, _data):
        try:
            tell(done, total)
        except BaseException as e:
            caught.append(e)
            return 1                       # PROGRESS_CANCEL（書きかけは OS が消す）
        return 0                           # PROGRESS_CONTINUE
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = k32.CopyFileExW
    fn.argtypes = [w.LPCWSTR, w.LPCWSTR, PROTO, w.LPVOID, ctypes.POINTER(w.BOOL), w.DWORD]
    fn.restype = w.BOOL
    ref = PROTO(_on)
    ok = fn(src, dst, ref, None, None, 0)
    err = ctypes.get_last_error()
    if caught:
        raise caught[0]
    if ok:
        return True
    if err in (39, 112):                   # 空き容量なし。写し直しても同じ
        raise ctypes.WinError(err)
    return False


def size_text(done, total) -> str:
    """«412 MB / 992 MB»（単位は全体に合わせる）。"""
    if total >= 1024 ** 3:
        return "%.2f GB / %.2f GB" % (done / 1024.0 ** 3, total / 1024.0 ** 3)
    return "%d MB / %d MB" % (done // 1024 ** 2, max(1, total // 1024 ** 2))
