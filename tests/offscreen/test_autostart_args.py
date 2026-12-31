# -*- coding: utf-8 -*-
"""Windows と同時に開始の登録が付ける引数を、main.py が受け付ける。

登録は «EXE --tray»。main.py の引数の一覧に --tray が無く、Windows の開始時に «知らない引数» として
終了の番号 2 で終わっていた。インストーラーの試験で見つけた。画面は出さず、自己検査と一緒に渡して確かめる。
"""
import os
import shlex
import subprocess
import sys
import tempfile
from _common import *  # noqa: F401,F403
from _common import finish

from core import autostart

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
out = os.path.join(tempfile.mkdtemp(prefix="mfm_autostart_args_"), "r.txt")
words = shlex.split(autostart.command().replace("\\", "/"))[1:]      # 登録に書く引数そのもの
r = subprocess.run([sys.executable, os.path.join(ROOT, "main.py")] + words + ["--selfcheck", "--selfcheck-out", out],
                   cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
ok = r.returncode == 0 and os.path.isfile(out)
print(("OK   " if ok else "FAIL ") + "登録の引数 %r で起動できる（終了の番号 %s）" % (words, r.returncode), flush=True)

# 知らない引数でも、標準出力の無い EXE（sys.stderr が None）でも、例外の窓を出さずに動く
os.remove(out)
code = ("import runpy,sys; sys.stdout=sys.stderr=None; sys.argv=%r; runpy.run_path(%r, run_name='__main__')"
        % (["main.py", "--old-flag", "--selfcheck", "--selfcheck-out", out], os.path.join(ROOT, "main.py")))
r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
ok2 = r.returncode == 0 and os.path.isfile(out)
print(("OK   " if ok2 else "FAIL ") + "知らない引数でも止まらない（終了の番号 %s）" % r.returncode, flush=True)
finish(ok and ok2)
