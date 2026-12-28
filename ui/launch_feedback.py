# -*- coding: utf-8 -*-
"""起動ボタンの «起動中»（2026-12-28）。

押した瞬間にボタンを «輪 + 経過の秒数» へ変え、窓が出たら戻す。Maya の起動は十数秒かかり、何も変わらないと
人は何度も押すため。その間の起動ボタンは受け取るだけで、もう 1 つは立ち上げない。
裏の Maya を呼び出した時も、普通に起動した時も同じ見せ方にする（どちらになったかは人に関係ない）。
"""
import time

from core import dcc_target as _dt, standby as sb
from core.compat import QObject, QTimer
from core.diag import swallow as _swallow
from core.i18n import tr


class LaunchFeedback(QObject):
    TICK_MS = 200
    NO_PID_SEC = 60.0            # ラッパー経由などで相手が分からない時に、待つのをやめる秒数
    MAX_SEC = 600.0

    def __init__(self, win):
        super().__init__(win)
        self._win, self._runs = win, {}
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def begin(self, app):
        """押した処理の一番初めに呼ぶ。この後の仕事で画面が止まっても、先に見た目が変わる。"""
        if app not in self._runs:
            self._runs[app] = {"t": time.monotonic(), "pid": None, "quiet": False}
        self._show(now=True)
        self._timer.start()

    def follow(self, app, pid, standby=False, quiet=False):
        """相手の番号が分かった。standby = 終わった時の後始末は裏起動の側がする。quiet = 0 で終わっても失敗ではない。"""
        r = self._runs.get(app)
        if r is not None:
            r.update(pid=int(pid) if pid else None, standby=standby, quiet=quiet, at=time.monotonic())

    def busy(self, app) -> bool:
        return app in self._runs

    def end(self, app):
        if self._runs.pop(app, None) is not None:
            last = getattr(self._win, "_last_launch", None)
            if last and last[0] == app:
                self._win._last_launch = None         # 窓が出た。すぐもう 1 つ起動してよい
        if not self._runs:
            self._timer.stop()
        self._show()

    def seconds(self, app) -> int:
        return int(time.monotonic() - self._runs[app]["t"])

    def _tick(self):
        for app, r in list(self._runs.items()):
            try:
                if self._over(app, r):
                    self.end(app)
            except Exception as _e:
                _swallow(_e, "ui/launch_feedback.py _tick")
                self.end(app)
        self._show()

    def _over(self, app, r) -> bool:
        now, pid = time.monotonic(), r["pid"]
        if now - r["t"] > self.MAX_SEC:
            return True
        if pid is None:
            return now - r.get("at", r["t"]) > self.NO_PID_SEC
        if sb.shown_windows(pid):
            sb.MINE.discard(pid)
            return True
        if _dt.born(pid) or r.get("standby"):
            return False
        if not r["quiet"]:
            self._win.statusBar().showMessage(
                tr("%s は、窓が出る前に終了しました", "%s closed before its window appeared")
                % self._win._dcc_label(app), 8000)
        return True

    def _show(self, now=False):
        h = getattr(self._win, "_dcc_hdr", None)
        app = getattr(self._win, "_dcc", "maya")
        if h is not None:
            h.set_launching(self.seconds(app) if app in self._runs else None)
            if now:
                h.launch_btn.repaint()                # 次の描画を待たない
