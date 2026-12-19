# -*- coding: utf-8 -*-
"""r155: インストーラから引き継いだ RedirectionGuard の回避（エクスプローラー経由の起動し直し）。"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import _common  # noqa: F401  （設定・ログの隔離）
from core import redirection_guard as rg

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)

def clear_mark():
    try:
        os.remove(rg._mark_path())
    except OSError:
        pass

calls = []
def fake_popen(cmd, **kw):
    calls.append(cmd)

# 1. 制限が無ければ何もしない
clear_mark(); calls.clear()
check("制限なし→起動し直さない", rg.relaunch_via_explorer_if_needed(argv=["x.exe"], enforced=False, popen=fake_popen) is False and not calls)
# 2. 制限あり→エクスプローラー経由で起動し直す
clear_mark(); calls.clear(); logs = []
r = rg.relaunch_via_explorer_if_needed(argv=["C:/App/MayaFileManager.exe"], enforced=True, popen=fake_popen, log=logs.append)
check("制限あり→起動し直す", r is True and len(calls) == 1)
check("エクスプローラーで起動", bool(calls) and calls[0][0].lower().endswith("explorer.exe"))
check("記録が残る", any("エクスプローラー" in m for m in logs))
# 3. 直後にもう一度→繰り返さない
calls.clear()
r = rg.relaunch_via_explorer_if_needed(argv=["C:/App/MayaFileManager.exe"], enforced=True, popen=fake_popen)
check("直後は繰り返さない", r is False and not calls)
# 4. 時間が経てばまた起動し直せる
calls.clear()
r = rg.relaunch_via_explorer_if_needed(argv=["C:/App/MayaFileManager.exe"], enforced=True, popen=fake_popen, now=time.time() + 600)
check("時間が経てば起動し直す", r is True and len(calls) == 1)
# 5. 引数付きの起動は起動し直さない（エクスプローラーは引数を渡せない）
clear_mark(); calls.clear()
r = rg.relaunch_via_explorer_if_needed(argv=["C:/App/MayaFileManager.exe", "--maya-ver", "2027"], enforced=True, popen=fake_popen)
check("引数付きは起動し直さない", r is False and not calls)
# 6. 起動に失敗しても例外を出さない
clear_mark()
def bad_popen(cmd, **kw):
    raise OSError("boom")
check("失敗しても落ちない", rg.relaunch_via_explorer_if_needed(argv=["a.exe"], enforced=True, popen=bad_popen) is False)
# 7. Windows 以外では is_enforced は False
if os.name != "nt":
    check("Windows 以外は False", rg.is_enforced() is False)
# 8. インストーラで RedirectionGuard=no
iss = open(os.path.join(os.path.dirname(__file__), "..", "..", "build_tools", "installer.iss"), encoding="utf-8").read()
check("installer.iss に RedirectionGuard=no", "RedirectionGuard=no" in iss)
# 9. main.py が起動前に呼んでいる
m = open(os.path.join(os.path.dirname(__file__), "..", "..", "main.py"), encoding="utf-8").read()
check("main.py が run_standalone の前に呼ぶ", m.find("relaunch_via_explorer_if_needed") < m.rfind("run_standalone(skip_launcher"))
clear_mark()
print("ALL OK" if not fails else "FAILED: %s" % fails)
sys.exit(1 if fails else 0)
