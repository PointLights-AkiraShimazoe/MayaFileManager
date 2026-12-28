# -*- coding: utf-8 -*-
"""もう一度起動された時に、開いている窓を前へ出す（2026-12-27）。

Windows は、裏にいるプロセスが自分で前へ出るのを止める（タスクバーが光るだけになる）。
前へ出る権利は «人が今起動した» 2 つ目の側にあるので、2 つ目が 1 つ目へ権利を渡してから知らせる。
渡す相手の pid はパイプの持ち主から取る。1 ファイルの exe は親（展開役）と子の 2 プロセスで、
窓もパイプも子が持つので、これで窓を持つ方に渡る。

権利が渡せなかった時も、窓の重なりだけは一番上へ出す。キーの入力先は奪わない。

別の仮想デスクトップにある時は、窓を今のデスクトップへ連れて来ない。Windows が、窓のある
デスクトップへ切り替える（タスクバーから選んだ時と同じ）。
"""
from core.diag import swallow as _swallow
from core.win_topmost import foreground_is_mine, is_windows, set_topmost


def pipe_server_pid(handle) -> int:
    """名前付きパイプの、待ち受けている側の pid。分からなければ 0。"""
    if not is_windows():
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.ULONG(0)
        ok = ctypes.windll.kernel32.GetNamedPipeServerProcessId(
            ctypes.c_void_p(int(handle)), ctypes.byref(pid))
        return int(pid.value) if ok else 0
    except Exception as _e:
        _swallow(_e, "core/win_front.py pipe_server_pid")
        return 0


def allow(pid) -> bool:
    """pid のプロセスに、前へ出る権利を渡す。こちらが権利を持っていなければ False。"""
    if not is_windows() or not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        return bool(ctypes.windll.user32.AllowSetForegroundWindow(wintypes.DWORD(int(pid))))
    except Exception as _e:
        _swallow(_e, "core/win_front.py allow")
        return False


def bring(win) -> str:
    """win を前へ出す。結果（記録用）は "front"（前面に出た）か "raised"（重なりだけ上へ出した）。"""
    from core.compat import QApplication, Qt
    t = getattr(win, "_tray", None)
    if t is not None:
        t.back()                 # 通知領域にしまってあれば、戻す用意をする
    c = getattr(win, "_compact_ctl", None)
    if c is not None and c.is_active():
        # 素の show() ではパックと本体が両方出たままになる。開くのは CompactController に任せる。
        # expand() は前にいない時は «奪わない» 開き方をするので、前へ出すのは下で行う
        c.expand()
    # «最小化» だけを外す。最大化していた窓は最大化に戻る。部品の側は最大化の印を落とすことが
    # あるので、窓そのものの状態も合わせて見る
    state = win.windowState()
    if win.isMinimized() and win.windowHandle() is not None:
        state |= win.windowHandle().windowStates()
    win.setAttribute(Qt.WA_ShowWithoutActivating, False)
    win.setWindowState((state & ~Qt.WindowMinimized) | Qt.WindowActive)
    win.show()
    win.raise_()
    # 答えを待っている窓がある間は、本体は操作を受け付けない。その窓を前へ出す
    target = QApplication.activeModalWidget() or win
    if target is not win:
        target.raise_()
    target.activateWindow()
    if foreground_is_mine():
        return "front"
    # 一度 «常に手前» にして戻すと、入力先を変えずに重なりだけ一番上になる
    keep = getattr(win, "is_always_on_top", None)
    keep = bool(keep()) if callable(keep) else False
    for w in ([win] if target is win else [win, target]):
        set_topmost(w, True)
        if not keep:
            set_topmost(w, False)
    return "raised"
