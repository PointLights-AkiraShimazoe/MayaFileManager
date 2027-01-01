# -*- coding: utf-8 -*-
"""UI スレッドを止めない stat（r146）。

実機 2026-10-16（島添）: 外付け SSD へのジャンクション配下（C:\\...\\<プロジェクト> →
A:）で、os.path.isdir() 1 回が 10〜20 秒かかることがあり、右クリック・
削除前の手放し・見張りの付け直し・ナビゲーションのたびに UI が固まった
（mfm_freeze.log: _release_fs_handles_for / _rearm_fs_watch_now /
_popup_context_menu の os.path.isdir で停止）。

方針: **UI スレッドでは待たない。**
  * 答えは裏のスレッドで取り、短い猶予（WAIT_SEC）だけ待つ
  * 間に合わなければ «それらしい仮の答え»（拡張子の有無など）を返し、
    本当の答えは後から効く（次の呼び出しから）
  * 同じパスの問い合わせは 1 本に束ねる（遅いボリュームで溜まらない）
  * 自分で動かした・消したパスは invalidate() で捨てる

正確さが要る所（名前変更の衝突判定・新規作成の空き名）では使わない。
MFM_DIAG=no_fast_stat で素の os.path に戻せる（切り分け用）。
"""
import os
import threading
import time

from core.diag import diag_off as _diag_off

WAIT_SEC = 0.05          # UI スレッドが待つ上限
TTL_SEC = 2.0            # 答えを信じる時間（その後は裏で取り直す）
MAX_WORKERS = 4
LATE_SEC = 1.0           # これより長く返らない問い合わせがあるドライブは «止まっている» とみなす
MOST_WORKERS = 24        # 止まったドライブにスレッドを取られても、ほかのドライブへは答えられるように足す上限
IDLE_SEC = 30.0          # 仕事が無ければスレッドを終える（Maya の中で入れ直しても増えない）

_lock = threading.Lock()
_cache = {}              # key -> (kind, monotonic)
_inflight = {}           # key -> threading.Event
_queue = []              # [(key, path, 調べる関数)]
_running = {}            # スレッド -> 始めた時刻
_cv = threading.Condition(_lock)
_workers = []

# kind: "dir" / "file" / "link" / "missing"


def _key(path):
    try:
        return os.path.normcase(os.path.normpath(path))
    except Exception:
        return path


def _stat_kind(path):
    try:
        if os.path.islink(path):
            return "link"
    except OSError:
        pass
    try:
        st = os.stat(path)
    except OSError:
        return "missing"
    import stat as _st
    if _st.S_ISDIR(st.st_mode):
        return "dir"
    return "file"


def _link_kind(path):
    """最後の要素がリンク（ジャンクションも）か。リンク先は見ない。"""
    try:
        os.readlink(path)
        return "link"
    except (OSError, ValueError):
        return "no"


def _real_dir(path):
    """リンクをたどった先がフォルダか。"""
    return "dir" if os.path.isdir(path) else "no"


_TAGS = ("link:", "real:")


def _drive(path):
    return os.path.splitdrive(path)[0].lower()


def _stopped(path, now):
    """_lock を持って呼ぶ。同じドライブに、返らないままの問い合わせがあるか。"""
    d = _drive(path)
    return any(ev.drive == d and now - ev.started > LATE_SEC for ev in _inflight.values())


def _worker():
    me = threading.current_thread()
    while True:
        with _cv:
            while not _queue:
                if not _cv.wait(IDLE_SEC) and not _queue:
                    _workers.remove(me)
                    return
            key, path, fn = _queue.pop(0)
            _running[me] = time.monotonic()
        try:
            kind = fn(path)
        except Exception:
            kind = "missing"
        with _cv:
            _running.pop(me, None)
            _cache[key] = (kind, time.monotonic())
            ev = _inflight.pop(key, None)
            if len(_cache) > 50000:
                _cache.clear()
        if ev is not None:
            ev.set()


def _ensure_workers():
    """_lock を持って呼ぶ。足りない分だけ起こす。"""
    now = time.monotonic()
    late = sum(now - t > LATE_SEC for t in _running.values())
    for i in range(len(_workers), min(MOST_WORKERS, MAX_WORKERS + late)):
        t = threading.Thread(target=_worker, daemon=True,
                             name="mfm-fast-stat-%d" % i)
        _workers.append(t)
        t.start()


def kind(path, wait=WAIT_SEC):
    """"dir"/"file"/"link"/"missing"。猶予内に取れなければ None（仮の答えは呼ぶ側）。"""
    return _ask(path, _stat_kind, "", wait)


def _ask(path, fn, tag, wait):
    if not path:
        return "missing"
    if _diag_off("no_fast_stat"):
        return fn(path)
    key = tag + _key(path)
    now = time.monotonic()
    with _cv:
        hit = _cache.get(key)
        fresh = hit is not None and (now - hit[1]) < TTL_SEC
        if not fresh:
            ev = _inflight.get(key)
            if _stopped(path, now):
                wait = 0.0             # 止まったドライブ。別のパスを聞いても 1 つずつは待たない
                if ev is None and sum(e.drive == _drive(path) for e in _inflight.values()) >= MAX_WORKERS:
                    return hit[0] if hit else None      # 問い合わせを積まない（ほかのドライブの分のスレッドを残す）
            if ev is None:
                ev = threading.Event()
                ev.started, ev.drive = now, _drive(path)
                _inflight[key] = ev
                _queue.append((key, path, fn))
                _ensure_workers()
                _cv.notify()
            elif now - getattr(ev, "started", now) > wait:
                # 既に猶予を使い切った問い合わせ。同じパスを連打されても
                # もう待たない（20 件選択で 20 回待つ、を避ける）
                wait = 0.0
        else:
            ev = None
    if fresh:
        return hit[0]
    if ev.wait(wait):
        with _cv:
            hit = _cache.get(key)
        return hit[0] if hit else None
    # 間に合わなかった。古い答えがあればそれ、無ければ None
    return hit[0] if hit else None


def _guess_dir(path):
    try:
        return not os.path.splitext(path.rstrip("/\\"))[1]
    except Exception:
        return False


def isdir(path, wait=WAIT_SEC):
    k = kind(path, wait)
    if k is None:
        return _guess_dir(path)
    return k == "dir"


def isfile(path, wait=WAIT_SEC):
    k = kind(path, wait)
    if k is None:
        return not _guess_dir(path)
    return k == "file"


def islink(path, wait=WAIT_SEC):
    k = kind(path, wait)
    return k == "link"


def exists(path, wait=WAIT_SEC):
    k = kind(path, wait)
    if k is None:
        return True              # 表示されていた物は «ある» と見なす
    return k != "missing"


def real_dir(path, wait=WAIT_SEC, unknown=True):
    """os.path.isdir と同じ（リンクはたどる）。間に合わない時は unknown。"""
    k = _ask(path, _real_dir, "real:", wait)
    return unknown if k is None else k == "dir"


def is_link(path, wait=WAIT_SEC):
    """リンクかジャンクションか。間に合わない時は «違う»。"""
    return _ask(path, _link_kind, "link:", wait) == "link"


def invalidate(*paths):
    """自分で動かした／消したパスの答えを捨てる（親フォルダも）。"""
    with _cv:
        for p in paths:
            if not p:
                continue
            k = _key(p)
            for t in _TAGS:
                _cache.pop(t + k, None)
            _cache.pop(k, None)
            try:
                _cache.pop(_key(os.path.dirname(p.rstrip("/\\"))), None)
            except Exception:
                pass


def clear():
    with _cv:
        _cache.clear()
