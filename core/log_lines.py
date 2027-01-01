# -*- coding: utf-8 -*-
"""記録（ログ）の追記。どのログもここを通し、画面のスレッドでファイルへ直接書かない（2027-01-01）。"""
import os
import threading

from core.side_lane import Lane

WAIT_SEC = 0.05          # 普段はこの間に書き終わる（落ちる直前の行も残る）
_lane = Lane("mfm-log", limit=5000)


def append(path, text, max_bytes=None):
    """path（文字列か、それを返す関数）へ text を足す。失敗しても何もしない。

    max_bytes を超えていたら、先に .1 へ回す。"""
    def _write():
        try:
            p = path() if callable(path) else path
            if not p:
                return
            if max_bytes:
                try:
                    if os.path.getsize(p) > max_bytes:
                        os.replace(p, p + ".1")
                except OSError:
                    pass
            with open(p, "a", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass
    if threading.current_thread() is threading.main_thread() or _lane.late():
        _lane.run(_write, WAIT_SEC)
    else:
        _write()                     # 裏のスレッドは、その場で書いてよい（待っても画面は止まらない）


def in_log_dir(name):
    """記録の置き場所の中の path。フォルダを作る仕事も、書く側のスレッドで行う。"""
    def _path():
        from core.log_dir import user_log_dir
        return os.path.join(user_log_dir(), name)
    return _path
