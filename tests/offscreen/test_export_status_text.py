# -*- coding: utf-8 -*-
"""r158（2026-11-29 アドバンスド動画の撮影で発見）:
«選択を書き出し» が終わった時、ステータスバーに «保存しました» と出ていた。
書き出しの時は «書き出しました»、シーンを保存の時は今までどおり «保存しました»。
"""
from _common import *  # noqa: F401,F403
from _common import finish

from core.i18n import tr
import ui.main_window_dcc as mwd

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


class _SB:
    def __init__(self):
        self.msgs = []

    def showMessage(self, m, *a):
        self.msgs.append(m)


class _Self:
    def __init__(self):
        self.sb = _SB()

    def statusBar(self):
        return self.sb


cls = [v for v in vars(mwd).values() if isinstance(v, type) and hasattr(v, "_on_bridge_done")][0]
s = _Self()
cls._on_bridge_done(s, True, tr("選択を書き出し %s", "Export Selection %s") % "a.fbx",
                    "saved:D:/x/a.fbx [選択 3 件 / 245760 bytes]")
check(s.sb.msgs and s.sb.msgs[-1].startswith(tr("書き出しました", "Exported")),
      "選択を書き出し → «書き出しました»（%r）" % (s.sb.msgs,))
s = _Self()
cls._on_bridge_done(s, True, tr("シーンを保存 %s", "Save Scene %s") % "a.ma", "saved:D:/x/a.ma [12 bytes]")
check(s.sb.msgs and s.sb.msgs[-1].startswith(tr("保存しました", "Saved")),
      "シーンを保存 → «保存しました»（%r）" % (s.sb.msgs,))
finish(not fails)
if fails:
    print("FAILED:", fails)
