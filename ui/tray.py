# -*- coding: utf-8 -*-
"""通知領域（2026-12-28）。裏起動がオンの間だけアイコンを出し、× で窓を閉じても Manager を残す。

裏の Maya と次の補充を続けるため。裏起動がオフなら、× は今までどおり終了する。
終わらせるのは、アイコンの «終了»・更新・Windows の終了・インストーラー（core/single_instance.py の quit）。
"""
from core import autostart, standby as sb
from core.compat import QApplication, QMenu, QObject, QTimer, QtWidgets
from core.diag import swallow as _swallow
from core.i18n import tr

NOTICED = "tray_noticed"


class Tray(QObject):

    def __init__(self, win, ctl):
        super().__init__(win)
        self._win, self._ctl = win, ctl
        self._icon = None
        self.away = False                    # 窓を閉じて、通知領域だけにいる
        self.compact_later = False           # 初めて開いた時に、前回のコンパクトへ戻す
        self._leaving = False                # 本当に終わる所（× と区別する）
        ctl.watchers.append(self.show_state)
        QApplication.instance().commitDataRequest.connect(self._session_end)
        self.sync()

    def sync(self):
        """裏起動のオン/オフに合わせて、アイコンを出す / しまう。"""
        on = self._ctl.on() and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()
        if on and self._icon is None:
            self._icon = QtWidgets.QSystemTrayIcon(self._win.windowIcon(), self)
            self._icon.activated.connect(self._clicked)
            self._icon.messageClicked.connect(self.open)
            self._menu = QMenu(self._win)
            self._menu.aboutToShow.connect(self._fill)
            self._fill()
            self._icon.setContextMenu(self._menu)
            self._icon.show()
        elif not on and self._icon is not None:
            self._icon.hide()
            self._icon.deleteLater()
            self._icon = None
            if self.away:                    # 窓もアイコンも無いまま残さない
                self.quit()

    def show_state(self, now):
        if self._icon is not None:
            # Windows の説明は 127 文字まで
            self._icon.setToolTip("\n".join(["Maya File Manager"] + now["tip"][:1] + now["texts"][:1])[:127]
                                  if now["view"] == "ready" else
                                  "\n".join(["Maya File Manager"] + now["tip"][:2])[:127])

    def _fill(self):
        m = self._menu
        m.clear()
        m.addAction(tr("開く", "Open")).triggered.connect(lambda *_a: self.open())
        a = m.addAction(tr("裏起動", "Standby"))
        a.setCheckable(True)
        a.setChecked(self._ctl.on())
        a.triggered.connect(lambda on=False: self._toggle(on))
        m.addSeparator()
        m.addAction(tr("終了", "Quit")).triggered.connect(lambda *_a: self.quit())

    def _toggle(self, on):
        if not on and self.away:
            self.open()                      # オフにすると残る理由が無くなる。黙って終わらず、窓を見せる
        # メニューの処理の中でアイコンごと消すと落ちるので、抜けてから
        QTimer.singleShot(0, lambda: self._ctl.set_enabled(on))

    def _clicked(self, why):
        if why in (QtWidgets.QSystemTrayIcon.Trigger, QtWidgets.QSystemTrayIcon.DoubleClick):
            self.open()

    # ── 窓をしまう / 戻す / 終わる ─────────────────────────────
    def keeps(self) -> bool:
        """今 × を押したら、通知領域に残るか。"""
        return self._icon is not None and not self._leaving and not getattr(self._win, "_rebuilding", False)

    def enter(self, quiet=False):
        """窓をしまって、通知領域だけにする。"""
        self.away = True
        app = QApplication.instance()
        app.setQuitOnLastWindowClosed(False)        # 残った小さな窓が閉じた時に、アプリごと終わらせない
        c = getattr(self._win, "_compact_ctl", None)
        if c is not None:
            c.sleep()
        self._win.hide()
        if not quiet and not self._win._sm.get(NOTICED, False):
            self._win._sm.set(NOTICED, True)
            self._icon.showMessage(
                "Maya File Manager",
                tr("裏起動のため、通知領域に残っています。終わる時は、アイコンの右クリック › 終了",
                   "Still running here to keep standby Maya ready. To quit, right-click this icon › Quit"),
                self._win.windowIcon(), 8000)

    def back(self):
        """しまってある窓を戻す前に呼ぶ（core/win_front.py）。"""
        if not self.away:
            return
        self.away = False
        QApplication.instance().setQuitOnLastWindowClosed(True)
        c = getattr(self._win, "_compact_ctl", None)
        if c is not None:
            c.wake()
        if self.compact_later:
            self.compact_later = False
            QTimer.singleShot(0, self._win._restore_compact_mode)

    def open(self):
        from core import win_front
        win_front.bring(self._win)
        self._ctl.refresh()

    def leave(self):
        """この後の close() は、しまわずに本当に閉じる。"""
        self._leaving = True

    def quit(self):
        self.leave()
        if self._icon is not None:
            self._icon.hide()
        self._win.close()
        QApplication.instance().quit()               # 裏の Maya は main.py の終わりで閉じる

    def _session_end(self, _manager=None):
        """Windows の終了・サインアウト。窓を閉じる求めを断ると、終了が止まる。"""
        self.leave()
        # ほかのアプリが終了を取りやめた時は、× の動きを元に戻す
        QTimer.singleShot(60000, lambda: setattr(self, "_leaving", False))


def quit_window(win):
    """win を閉じてアプリを終える。裏起動がオンでも残らない。"""
    t = getattr(win, "_tray", None)
    if t is not None:
        t.quit()
    else:
        win.close()
        QApplication.instance().quit()


def sync_all(win):
    """裏起動か自動起動の設定が変わった。"""
    try:
        t = getattr(win, "_tray", None)
        if t is not None:
            t.sync()
        autostart.sync(win._sm)
    except Exception as _e:
        _swallow(_e, "ui/tray.py sync_all")
