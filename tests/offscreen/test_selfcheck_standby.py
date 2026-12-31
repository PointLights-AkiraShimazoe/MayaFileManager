# -*- coding: utf-8 -*-
"""EXE の自己検査が、裏起動の部品の欠けを見つける。

リリースのビルドは «--selfcheck が 0 で終わる» 事だけを見て公開へ進む。裏起動の部品が一覧に無いと、
部品の抜けた EXE でも合格する。揃っていれば合格し、1 つでも欠ければ不合格になる事を確かめる。
"""
import contextlib
import io
import os
import sys
import tempfile
from _common import *  # noqa: F401,F403
from _common import finish

import main

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


out = os.path.join(tempfile.mkdtemp(prefix="mfm_selfcheck_test_"), "r.txt")


def run_check():
    # わざと欠けさせた時の Traceback が画面に出ると、一式の判定（run_offscreen）が失敗と数える
    with contextlib.redirect_stdout(io.StringIO()):
        code = main.selfcheck(out)
    with open(out, encoding="utf-8") as f:
        return code, f.read()


code, text = run_check()
check(code == 0, "揃っていれば合格する")

PARTS = ["core.standby", "core.autostart", "core.win_front", "plsstandby", "plsstandby.host",
         "plsstandby.files", "plsstandby.win", "ui.maya_standby", "ui.tray"]
for name in PARTS:
    keep = sys.modules.get(name)
    sys.modules[name] = None                 # import すると ImportError になる
    try:
        code, text = run_check()
    finally:
        if keep is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = keep
    check(code == 1 and name in text, "%s が欠けると不合格になる" % name)

import plsstandby  # noqa: E402
real = plsstandby.__file__
plsstandby.__file__ = os.path.join(os.path.dirname(out), "__init__.py")
try:
    code, text = run_check()
finally:
    plsstandby.__file__ = real
check(code == 1 and "agent.py" in text, "agent.py のファイルが無いと不合格になる")

code, _ = run_check()
check(code == 0, "元に戻すと、また合格する")
finish(not fails)
