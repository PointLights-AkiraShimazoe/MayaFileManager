# -*- coding: utf-8 -*-
"""2026-12-18（ユーザー報告: «シーンを点検しています…» の窓が出たまま）:
コンパクトに畳む時に一緒に隠した道具窓を、開く時に出し直していた。畳んでいる間に点検が終わって
閉じた窓も出し直され、閉じるボタンも無いまま残った。役目を終えた窓は出し直さない。"""
from _common import *  # noqa: F401,F403
from _common import app, finish, run
from core.compat import QWidget, QRect
from ui.stale_plugin_dialog import StaleBusyDialog


def step():
    from ui import compact_mode as cm
    cls = [c for c in vars(cm).values() if isinstance(c, type) and hasattr(c, "_show_tool_windows")][0]
    host = QWidget()
    host.show()
    busy = StaleBusyDialog("A02_04.ma", parent=host)
    busy.show()
    other = QWidget(host, cm.Qt.Window)
    other.show()
    app.processEvents()
    fake = type("F", (), {})()
    fake._tool_windows = [(busy, QRect(busy.geometry())), (other, QRect(other.geometry()))]
    for w, _r in fake._tool_windows:
        w.hide()
    busy.finish()                       # 畳んでいる間に点検が終わった
    app.processEvents()
    cls._show_tool_windows(fake)
    app.processEvents()
    assert not busy.isVisible(), "終わった点検の窓を出し直さない"
    assert other.isVisible(), "ほかの道具窓は今までどおり出し直す"
    print("finished busy window is not restored: OK")
    finish(True)


run(step, delay=100)
