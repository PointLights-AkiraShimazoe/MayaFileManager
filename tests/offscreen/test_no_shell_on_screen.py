# -*- coding: utf-8 -*-
"""テストは人の画面に窓・ダイアログを出さない（2026-12-11）。

全スイートの途中で本物のエクスプローラーが一時フォルダを開き、後始末で消えたフォルダに
«場所が利用できません» が人の画面に出た（原因は test_p4_fallback_and_report の差し替え漏れ）。
_common.py が起動の入口を «記録するだけ» に差し替えていること、記録が残ったテストは
finish() で FAIL になることを確かめる。
"""
import os
import subprocess
import webbrowser
from _common import *  # noqa: F401,F403
from _common import finish, tmpdir, shell_calls, _is_shell_cmd
import core.file_operations as fo
from core.compat import QtGui, QtCore

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


d = tmpdir()
shell_calls(clear=True)
fo.reveal_in_explorer(d)
got = shell_calls(clear=True)
check(len(got) == 1 and got[0][0] in ("Popen", "ShellExecuteEx"),
      "エクスプローラーで表示は記録だけで、本物は開かない（%r）" % [g[:2] for g in got])

f = os.path.join(d, "a.txt")
open(f, "w").close()
fo.open_with_default_app(f)
got = shell_calls(clear=True)
check(len(got) >= 1, "既定のアプリで開くも記録だけ（%r）" % [g[:2] for g in got])

webbrowser.open("https://example.com/")
QtGui.QDesktopServices.openUrl(QtCore.QUrl("https://example.com/"))
got = shell_calls(clear=True)
check([g[0] for g in got] == ["webbrowser.open", "QDesktopServices.openUrl"],
      "ブラウザ・URL も記録だけ（%r）" % [g[0] for g in got])

if hasattr(os, "startfile"):
    os.startfile(d)
    check(len(shell_calls(clear=True)) == 1, "os.startfile も記録だけ")

for args, want in ((["explorer", "/select,", "x"], True), ('explorer /select,"C:\\a b\\c.ma"', True),
                   (["cmd", "/c", "start", "", "x"], True), (["xdg-open", "x"], True),
                   (["p4", "info"], False), ([os.sys.executable, "-c", "pass"], False)):
    check(_is_shell_cmd(args) is want, "%r は %s" % (args, "止める" if want else "そのまま通す"))

# 普通のコマンドは今まで通り動く
r = subprocess.run([os.sys.executable, "-c", "print('ok')"], capture_output=True, text=True)
check(r.stdout.strip() == "ok" and not shell_calls(), "普通の子プロセスは止めない")

finish(not fails)
