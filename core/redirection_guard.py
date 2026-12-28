# -*- coding: utf-8 -*-
"""«ジャンクションを辿らない» 制限（RedirectionGuard）の検出と回避（r155、2026-12-19）。

ユーザー報告（2026-12-19）: Update で入れ直した後、Manager から起動した Maya で
Arnold（mtoa.mll）が «信頼されていないマウントポイントが含まれているため、パスを
スキャンできません»（WinError 448）で読み込めない。v0.9.27 の PATH の修正では
直っていなかった。

原因: Inno Setup（6.5 以降の既定 RedirectionGuard=yes）がインストーラ自身に掛けた
RedirectionGuard が、インストーラから起動したプロセスへ «引き継がれる»（Inno Setup 7 で
直された Inno の不具合）。Update ボタンの更新・インストール完了画面の «起動» では
Manager がインストーラの子として起動するので、Manager にも、そこから起動する Maya
にも同じ制限が掛かる。Maya は PATH の Java・Codex 等のジャンクション（一般ユーザーが
作ったもの）を越えられず、mtoa の依存 DLL の探索が止まる。Manager を通さずに起動した
Maya では同じ PATH でも読み込める（2026-12-19 に専用 Maya で確認）。

対策:
  * installer.iss で RedirectionGuard=no（インストーラ側の元を断つ）
  * 起動時にこの制限が掛かっていたら、エクスプローラー経由で起動し直す
    （エクスプローラーの子になれば制限は引き継がれない）。他のツールから起動された
    場合の保険。続けて起動し直さないよう、直近に起動し直した印を一時フォルダに残す。
"""
from __future__ import annotations

import os
import sys
import time

_PROCESS_REDIRECTION_TRUST_POLICY = 16   # PROCESS_MITIGATION_POLICY の値
_MARK_NAME = "mfm_redirection_guard_relaunch.txt"
_MARK_TTL = 90.0                          # 秒。これより新しい印があれば起動し直さない


def is_enforced() -> bool:
    """このプロセスに RedirectionGuard（Enforce）が掛かっているか。
    Windows 以外・API が無い（古い Windows）・取得に失敗した時は False。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = getattr(k32, "GetProcessMitigationPolicy", None)
        if fn is None:
            return False
        fn.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
        fn.restype = wintypes.BOOL
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        flags = wintypes.DWORD(0)
        ok = fn(k32.GetCurrentProcess(), _PROCESS_REDIRECTION_TRUST_POLICY,
                ctypes.byref(flags), ctypes.sizeof(flags))
        return bool(ok) and bool(flags.value & 0x1)
    except Exception:
        return False


def _mark_path() -> str:
    import tempfile
    return os.path.join(tempfile.gettempdir(), _MARK_NAME)


def _recently_relaunched(now: float) -> bool:
    try:
        return (now - os.path.getmtime(_mark_path())) < _MARK_TTL
    except OSError:
        return False


def relaunch_via_explorer_if_needed(argv=None, log=None, enforced=None,
                                    popen=None, now=None) -> bool:
    """制限が掛かっていればエクスプローラー経由で自分を起動し直す。
    起動し直したら True（呼び出し側は終了する）。

    起動し直さない時: 制限が無い／配布版（exe）でない／引数付きで起動された
    （エクスプローラーは引数を渡せない）／直近に起動し直したばかり（OS 全体で
    掛かっている等で、起動し直しても外れない時に繰り返さない）。"""
    argv = list(sys.argv if argv is None else argv)
    say = log or (lambda _m: None)
    enforced = is_enforced() if enforced is None else enforced
    if not enforced:
        return False
    if not getattr(sys, "frozen", False) and popen is None:
        say("redirection-guard: 有効（開発版なので起動し直さない）")
        return False
    if len(argv) > 1:
        say("redirection-guard: 有効（引数付きの起動なので起動し直さない）")
        return False
    now = time.time() if now is None else now
    if _recently_relaunched(now):
        say("redirection-guard: 有効のまま（直前に起動し直し済み。繰り返さない）")
        return False
    exe = os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                          else (argv[0] if argv else sys.executable))
    explorer = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
    try:
        with open(_mark_path(), "w", encoding="utf-8") as f:
            f.write("%s\n" % exe)
    except OSError:
        pass
    try:
        if popen is None:
            from core.child_launch import popen
        from core.child_launch import independent_env
        popen([explorer, exe], close_fds=True, env=independent_env())
    except Exception as e:
        say("redirection-guard: 有効。起動し直しに失敗 %r" % (e,))
        return False
    say("redirection-guard: 有効だったのでエクスプローラー経由で起動し直す")
    return True
