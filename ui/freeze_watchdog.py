# -*- coding: utf-8 -*-
"""UI スレッドのフリーズ見張り（r146 で ui/main_window_dcc.py から分離）。

MainWindow から ``install(window)`` を 1 回呼ぶ。見張りはプロセスに 1 本だけで、
ウィンドウは «脈拍» を打つタイマーを持つだけ。詳しい経緯は install() の docstring。
"""
from core.diag import swallow as _swallow
from core.diag import diag_off as _diag_off
import os
import threading
from core.compat import QtCore, QTimer


# ---------------------------------------------------------------------------
# フリーズ見張りの «プロセスに 1 つだけ» の持ち物（r146）
#   ウィンドウごとに持つと、2 枚目を作った時に 1 枚目の file が回収され、
#   faulthandler が閉じた fd を書きに行って落ちる。詳しくは
#   _install_freeze_watchdog の docstring。
# ---------------------------------------------------------------------------
_FREEZE_BEAT = [0.0]          # 最後に UI スレッドが生きていた時刻
_FREEZE_WD_INSTALLED = False  # 見張りを入れたか
_FREEZE_WD_FILE = None        # faulthandler に渡した file（絶対に手放さない）
_FREEZE_REARM = None          # ネイティブダンプの再武装（既定は None）


_FREEZE_WINDOWS = set()         # 見張っている窓の印（窓そのものは持たない）
_FREEZE_WATCHING = [False]
_FREEZE_LOCK = threading.Lock()


class _Beat(QTimer):
    """窓ごとの脈。窓と一緒に消える。"""

    def __init__(self, window):
        super().__init__(window)
        self.token = object()

    def finish(self):
        """アプリの終了が始まった。片付けの間は脈が打てないので、見張りから外れる。"""
        _FREEZE_WINDOWS.discard(self.token)


def install(window):
    """UI スレッドが 1.5 秒以上止まったら、その瞬間のスタックを記録する。

    出力先は **ユーザープロファイル直下**（~/.maya_file_manager/logs）。
    r117: 以前はツールフォルダ直下に書いていたため、**ツールを置いた
    ドライブが無応答になると記録そのものがブロック**され、肝心な時に
    何も残らなかった（2026-10-01、D: 無応答時に実際に発生）。

    r146（重要・2026-10-14 に実機で特定）
    ------------------------------------
    ここが **アプリをランダムに落としていた**。Windows + Maya の Python
    3.13 で、回帰スイートが 3221225477（ACCESS_VIOLATION）で断続的に
    落ちる件を追ったところ、犯人は faulthandler の
    ``dump_traceback_later`` だった（これを止めると 2/6 → 6/6 合格）。
    理由は 2 つ。

    1. ``dump_traceback_later`` は **GIL を持たない C のスレッド**から
       全スレッドのフレームを歩く。UI スレッドが «止まっている» ように
       見えても、実際には C++ 側で Python のフレームを組み替えている
       最中なので、歩いた先が解放済みになりうる。
    2. 渡した file を **こちらが手放すと落ちる**。ウィンドウごとに
       ``window._fh_file`` を開いていたので、2 枚目のウィンドウを作って
       1 枚目が回収されると、faulthandler は閉じた fd を書きに行く。

    対策:
    * 仕掛けは **プロセスに 1 つだけ**（ウィンドウを何枚作っても 1 回）。
    * file は **モジュール変数で持ち続ける**（回収させない）。
    * ``dump_traceback_later`` は **既定で使わない**。本当に必要な時だけ
      ``MFM_FREEZE_DUMP=1`` で入れる（調査用。製品では使わないこと）。
      普段は Python 側の見張り（_current_frames）だけで記録する。
    """
    if _diag_off("no_freeze_watchdog"):
        return
    import time as _time
    import sys as _sys
    import traceback as _tb
    from ui.browser_panel import _mfm_log, _MFM_FREEZE_LOG
    global _FREEZE_WD_INSTALLED, _FREEZE_WD_FILE, _FREEZE_REARM
    freeze_log = _MFM_FREEZE_LOG

    def _dump(text):
        try:
            with open(freeze_log, "a", encoding="utf-8") as f:
                import datetime
                f.write("[%s] %s\n"
                        % (datetime.datetime.now().strftime("%H:%M:%S"),
                           text))
        except OSError:
            pass
        _mfm_log(text)

    if not _FREEZE_WD_INSTALLED:
        _FREEZE_WD_INSTALLED = True
        # ── クラッシュ時の記録（これは «落ちた時だけ» 走るので安全）──
        try:
            import faulthandler
            import datetime as _dt
            # モジュール変数で持つ＝プロセスが終わるまで閉じない。
            _FREEZE_WD_FILE = open(freeze_log, "a", encoding="utf-8")
            _FREEZE_WD_FILE.write("\n[%s] === faulthandler 監視開始 ===\n"
                                  % _dt.datetime.now().strftime("%H:%M:%S"))
            _FREEZE_WD_FILE.flush()
            faulthandler.enable(file=_FREEZE_WD_FILE, all_threads=True)
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py faulthandler.enable")

        # ── «止まっている最中» のネイティブダンプ（既定は入れない）──
        if os.environ.get("MFM_FREEZE_DUMP"):
            def _rearm():
                try:
                    import faulthandler
                    faulthandler.dump_traceback_later(
                        1.5, repeat=False, file=_FREEZE_WD_FILE, exit=False)
                except Exception as _e:
                    _swallow(_e, "ui/main_window_dcc.py _rearm")
            _FREEZE_REARM = _rearm
            _rearm()

    _FREEZE_BEAT[0] = _time.monotonic()
    t = _Beat(window)
    with _FREEZE_LOCK:
        _FREEZE_WINDOWS.add(t.token)
        start = not _FREEZE_WATCHING[0]
        _FREEZE_WATCHING[0] = True
    if start:
        main_id = threading.get_ident()
        main_native = threading.get_native_id()

        native_done = [0, -10.0]     # [この停止で取った回数, 取った時の停止秒]

        def _watch():
            last_dump = 0.0
            while True:
                _time.sleep(0.5)
                with _FREEZE_LOCK:
                    if not _FREEZE_WINDOWS:
                        # 窓が無い（閉じた・Maya の終了中）。脈が止まるのは当たり前なので見張らない
                        _FREEZE_WATCHING[0] = False
                        return
                now = _time.monotonic()
                stalled = now - _FREEZE_BEAT[0]
                if stalled < 1.5:
                    native_done[0], native_done[1] = 0, -10.0   # 次の停止に備える
                if stalled > 1.5 and now - last_dump > 5.0:
                    # r108: ドラッグ等 «意図して UI スレッドを握っている»
                    # 区間は記録しない（本物のフリーズが埋もれるため）
                    try:
                        from ui.browser_panel import mfm_blocking_reason
                        if mfm_blocking_reason():
                            continue
                    except Exception as _e:
                        _swallow(_e, "ui/main_window_dcc.py _watch")
                    last_dump = now
                    try:
                        frames = _sys._current_frames()
                        frm = frames.get(main_id)
                        if frm is not None:
                            _dump("=== UIフリーズ検出 (%.1f秒停止) "
                                  "メインスレッド ===\n%s"
                                  % (stalled, "".join(_tb.format_stack(frm))))
                        # r146（実機 2026-10-16 16:00、フォルダ移動後に 40 秒超）:
                        # メインスレッドが app.exec() の中（C++）で止まっている
                        # 時は、Python 側だけでは何も分からない。長い停止では
                        # 他のスレッドの Python スタックも 1 回だけ出し、
                        # «誰がロックを握っていたか» を後から追えるようにする。
                        if stalled > 5.0 and frm is not None:
                            names = {t.ident: t.name for t in threading.enumerate()}
                            parts = []
                            for tid, f in frames.items():
                                if tid == main_id:
                                    continue
                                parts.append("--- thread %s (%s)\n%s" % (
                                    tid, names.get(tid, "?"),
                                    "".join(_tb.format_stack(f, limit=6))))
                            if parts:
                                _dump("=== 他スレッド（参考） ===\n" + "".join(parts))
                        # r146（ユーザー報告 2026-11-02、P4V の取得中に 33 秒）:
                        # Python 側が app.exec() だけ＝ Qt の C++ の中で止まっている。
                        # 別プロセスに C++ 側の呼び出し履歴を取らせる（1 回の停止に
                        # つき 8 秒と 20 秒の 2 回まで）。
                        if stalled > 8.0 and native_done[0] < 2 and \
                                stalled > native_done[1] + 10.0:
                            native_done[0] += 1
                            native_done[1] = stalled
                            try:
                                from core import native_stack as _ns
                                _ns.capture_async(main_native, freeze_log,
                                                  "%.0f 秒停止" % stalled)
                            except Exception as _e:
                                _swallow(_e, "ui/freeze_watchdog.py native_stack")
                    except Exception as _e:
                        _swallow(_e, "ui/main_window_dcc.py _watch(dump)")
                    # 途中の値を持ち続けない。Maya やほかのツールの部品まで生かし、
                    # それがこのスレッドで消えることになる（2026-12-26）
                    frames = frm = f = None

        threading.Thread(target=_watch, daemon=True,
                         name="mfm-freeze-watchdog").start()

    # ── 脈拍はウィンドウごとに打つ（見張りはプロセスに 1 つ）──────
    def _heartbeat():
        _FREEZE_BEAT[0] = _time.monotonic()
        if _FREEZE_REARM is not None:
            _FREEZE_REARM()

    token = t.token
    t.destroyed.connect(lambda *_a: _FREEZE_WINDOWS.discard(token))
    app = QtCore.QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(t.finish)      # t が消えれば接続も外れる
    t.setInterval(200)
    t.timeout.connect(_heartbeat)
    t.start()
    window._wd_timer = t
