# -*- coding: utf-8 -*-
"""Update ボタン（メニューの «ヘルプ» の右）。仕組みは core/updater.py。"""
from core.diag import swallow as _swallow
from core.i18n import tr

import os
import time

from core.compat import QObject, Qt, QTimer, QToolButton, Signal, QtCore as _QtCore

QEvent = _QtCore.QEvent


class UpdateController(QObject):
    """新しい版があればメニューバーの右端（«ヘルプ» の右）に Update ボタンを出す。"""
    _found = Signal(object)            # 別スレッドの結果を UI スレッドへ

    def __init__(self, window, menubar, relayout=None, parent=None):
        super().__init__(parent or window)
        self._win = window
        self._mb = menubar
        self._relayout = relayout
        self._info = None
        self._busy = False
        self.btn = QToolButton(menubar)
        self.btn.setObjectName("mfmUpdateBtn")
        self.btn.setText("Update")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setAutoRaise(False)
        self.btn.clicked.connect(lambda _c=False: self.start_update())
        self.btn.hide()
        # 角のボタンは隠していてもメニューバーの幅に数えられる（ヘッダの中央寄せがずれる）ので、
        # 出す時だけ角に置く（_show）
        self._found.connect(self._on_found)
        self._timer = QTimer(self)
        from core import updater
        self._timer.setInterval(updater.CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self.check_now)
        self._started = False
        self._last_check = None           # time.monotonic()。None = まだ確かめていない

    # ── 確認 ────────────────────────────────────────────────────────
    def start(self, first_delay_ms=5000):
        """起動の少し後に 1 回、以後は定期的に確認する。"""
        if os.environ.get("MFM_NO_UPDATE_CHECK"):
            return
        self._cleanup()
        # インストーラが起動し直した直後は Setup.exe がまだ使用中のことがあるので、もう一度
        QTimer.singleShot(60 * 1000, self._cleanup)
        QTimer.singleShot(first_delay_ms, self.check_now)
        self._timer.start()
        self._started = True
        # r156: 窓を前に出した時にも、前回から RECHECK_ON_ACTIVATE_S 以上経っていれば確かめる
        try:
            self._win.installEventFilter(self)
        except Exception as _e:
            _swallow(_e, "ui/update_ui.py installEventFilter")

    def eventFilter(self, obj, ev):
        try:
            if obj is self._win and ev.type() == QEvent.WindowActivate:
                self.check_if_stale()
        except Exception as _e:
            _swallow(_e, "ui/update_ui.py eventFilter")
        return False

    def check_if_stale(self, now=None):
        """前回の確認から十分経っていれば確かめる。確かめたら True。"""
        from core import updater
        if not self._started or self._busy:
            return False
        now = time.monotonic() if now is None else now
        if self._last_check is not None and now - self._last_check < updater.RECHECK_ON_ACTIVATE_S:
            return False
        self.check_now()
        return True

    def _cleanup(self):
        try:
            from core import updater
            updater.cleanup_leftovers()
        except Exception as _e:
            _swallow(_e, "ui/update_ui.py cleanup")

    def check_now(self):
        from core import updater
        self._last_check = time.monotonic()
        # 6 時間ごとの数え直し（窓を前に出して確かめた直後に、続けて確かめない）
        if self._timer.isActive():
            self._timer.start()
        updater.check_async(self._found.emit)

    def _on_found(self, info):
        self._info = info
        self._show(bool(info))

    def _show(self, on):
        if on and self._info:
            self.btn.setToolTip(tr("新しい版 %s があります。押すとダウンロードして更新し、再起動します",
                                   "%s is available. Click to download, update and restart")
                                % self._info["tag"])
        if on:
            self._mb.setCornerWidget(self.btn, Qt.TopRightCorner)
            self.btn.show()
        else:
            self.btn.hide()
            if self._mb.cornerWidget(Qt.TopRightCorner) is self.btn:
                self._mb.setCornerWidget(None, Qt.TopRightCorner)
        self._mb.updateGeometry()
        self._apply_layout()
        # メニューバーの大きさ（角のボタン込み）は次の配置の時に決まるので、もう一度並べ直す
        QTimer.singleShot(0, self._apply_layout)

    def _apply_layout(self):
        try:
            self._mb.adjustSize()
            if self._relayout is not None:
                self._relayout()
        except Exception as _e:
            _swallow(_e, "ui/update_ui.py relayout")

    # ── 更新 ────────────────────────────────────────────────────────
    def start_update(self):
        if self._busy or not self._info:
            return
        from core import updater
        if not updater.can_self_update():
            # zip 版・開発版: その場では入れ替えられないのでリリースのページを開く
            import webbrowser
            try:
                webbrowser.open(self._info.get("page") or updater.RELEASES_PAGE)
            except Exception as _e:
                _swallow(_e, "ui/update_ui.py open page")
            return
        self._busy = True
        self._download_and_restart()

    def _download_and_restart(self):
        import threading
        from core import updater
        from core.compat import QProgressDialog, QMessageBox
        dlg = QProgressDialog(tr("%s をダウンロードしています…", "Downloading %s…") % self._info["tag"],
                              tr("キャンセル", "Cancel"), 0, 100, self._win)
        dlg.setWindowTitle(tr("更新", "Update"))
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        state = {"done": False, "path": "", "err": None, "pct": 0}

        def work():
            try:
                # 2026-12-18（ユーザー報告: HTTP Error 404）: 見つけた後にそのリリースが取り下げ・差し替え
                # られていると、覚えていた URL が無い。押した時に最新をもう一度聞いてから落とす
                fresh = updater.check_for_update()
                if fresh:
                    self._info = fresh
                    state["tag"] = fresh["tag"]
                elif fresh is None and updater.fetch_latest() is not None:
                    state["uptodate"] = True
                    state["done"] = True
                    return
                state["path"] = updater.download(
                    self._info,
                    progress=lambda d, t: state.__setitem__("pct", int(d * 100 / t) if t else 0),
                    cancelled=dlg.wasCanceled)
            except Exception as e:
                state["err"] = e
            state["done"] = True
        threading.Thread(target=work, name="mfm-update-dl", daemon=True).start()
        timer = QTimer(dlg)
        timer.setInterval(100)

        def tick():
            dlg.setValue(state["pct"])
            if not state["done"]:
                return
            timer.stop()
            dlg.close()
            self._busy = False
            if state.get("uptodate"):
                self._on_found(None)
                QMessageBox.information(self._win, tr("更新", "Update"),
                                        tr("今の版が最新です（見つけた版は取り下げられました）。",
                                           "You already have the latest version (the release found earlier was withdrawn)."))
                return
            if state["err"] is not None:
                if isinstance(state["err"], updater.Cancelled):
                    return
                QMessageBox.warning(self._win, tr("更新", "Update"),
                                    tr("更新をダウンロードできませんでした。\n%s",
                                       "Could not download the update.\n%s") % (state["err"],))
                return
            self._restart_into(state["path"])
        timer.timeout.connect(tick)
        timer.start()
        dlg.show()

    def _restart_into(self, setup):
        """インストーラに入れ替えと再起動を任せて、Manager を終了する。"""
        from core import updater
        from core.compat import QApplication
        try:
            updater.run_installer(setup)
        except Exception as e:
            from core.compat import QMessageBox
            QMessageBox.warning(self._win, tr("更新", "Update"),
                                tr("更新を始められませんでした。\n%s", "Could not start the update.\n%s") % (e,))
            return
        try:
            self._win.close()
        finally:
            QApplication.quit()
