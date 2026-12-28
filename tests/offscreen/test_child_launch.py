# -*- coding: utf-8 -*-
"""2026-12-26: 配布版の «DLL を探す場所»（SetDllDirectoryW）が、起動した Maya などへ引き継がれ、
Maya が展開先の VCRUNTIME140.dll を掴んで «Failed to remove temporary directory» が出た件と、
フリーズの記録用に起動した自分の exe が «Failed to start embedded python interpreter!» で
落ちたと見られる件（core/child_launch.py・core/native_stack.py）。

確かめること:
  1) 素の Popen では引き継がれる（前提）。popen / run では渡らず、ShellExecute（external_app）の瞬間も既定に戻っている
  2) 起動の失敗・中での例外・複数スレッドの重なりの後も、元の値へ戻る
  3) run の終了待ちの間は元の値に戻っている。時間切れも subprocess.run と同じ
  4) 配布版以外では何もしない
  5) 記録用は PYINSTALLER_RESET_ENVIRONMENT=1・展開先を指す変数なしで起動し、失敗を記録する
  6) core / ui / main.py に、共通の入口を通らない起動が無い
"""
import ast
import io
import os
import subprocess
import sys
import threading
import time
from unittest import mock
from _common import *  # noqa: F401,F403
from _common import finish, tmpdir
from core import child_launch as cl
from core import native_stack as ns

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
work = tmpdir("mfm_child_launch")
MEI = os.path.join(work, "_MEI0000abcd2")
os.makedirs(MEI)
frozen = lambda: mock.patch.object(sys, "frozen", True, create=True)   # noqa: E731

PROBE = os.path.join(work, "probe.py")
with io.open(PROBE, "w", encoding="utf-8") as f:
    f.write("import ctypes, os, sys, time\n"
            "b = ctypes.create_unicode_buffer(1000)\n"
            "ctypes.windll.kernel32.GetDllDirectoryW(1000, b)\n"
            "if len(sys.argv) > 1 and sys.argv[1] != '-':\n"
            "    open(sys.argv[1] + '.tmp', 'w', encoding='utf-8').write('[%s]' % b.value)\n"
            "    os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n"
            "print('[%s]' % b.value, flush=True)\n"
            "time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 0)\n")
CMD = [sys.executable, PROBE]
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

if os.name == "nt":
    before = cl.get_dll_directory()
    cl._set_dll_directory(MEI)
    try:
        # 1) 前提
        raw = subprocess.run(CMD, capture_output=True, text=True, creationflags=FLAGS).stdout
        check(MEI in raw, "素の起動では «DLL を探す場所» が子へ引き継がれる（前提・%r）" % raw.strip())
        with frozen():
            r = cl.run(CMD, capture_output=True, text=True, creationflags=FLAGS)
            check(r.returncode == 0 and r.stdout.strip().endswith("[]"), "run: 子へ渡らない（%r）" % r.stdout.strip())
            p = cl.popen(CMD, stdout=subprocess.PIPE, text=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            out = p.communicate(timeout=60)[0]
            check(out.strip().endswith("[]"), "popen（Maya と同じ起動の印）: 子へ渡らない（%r）" % out.strip())
            check(cl.get_dll_directory() == MEI, "起動した後は元の値へ戻る")

            # ShellExecute
            # （テストは人の画面に窓を出さない決まりなので、呼ぶ所だけ差し替えて、その瞬間の値を見る）
            from core import file_operations as fo
            at = []
            tgt = os.path.join(work, "open me.txt")
            io.open(tgt, "w").close()
            with mock.patch.object(fo, "_windows_shell_open", lambda p: (at.append(cl.get_dll_directory()), True)[1]), \
                    mock.patch.object(fo.subprocess, "Popen", lambda *a, **k: at.append(cl.get_dll_directory())):
                fo.open_with_default_app(tgt)
                fo.reveal_in_explorer(tgt)
            check(at == ["", ""], "既定のアプリで開く・エクスプローラーで表示: 呼ぶ瞬間は既定に戻っている（%r）" % (at,))
            check(cl.get_dll_directory() == MEI, "external_app の後も元の値へ戻る")

            # 2) 例外
            try:
                cl.popen([os.path.join(work, "no_such.exe")])
                raised = False
            except OSError:
                raised = True
            check(raised and cl.get_dll_directory() == MEI, "起動に失敗しても元の値へ戻る（例外はそのまま出る）")
            try:
                with cl.external_launch():
                    inner = cl.get_dll_directory()
                    raise ValueError("x")
            except ValueError:
                pass
            check(inner == "" and cl.get_dll_directory() == MEI, "中で例外が出ても元の値へ戻る")

            # 2) 重なり: 先に始めた方が先に終わっても、残りが終わるまで戻さない
            a_in, b_in, a_go, b_go = (threading.Event() for _ in range(4))

            def hold(entered, go):
                with cl.external_launch():
                    entered.set()
                    go.wait(30)
            ta = threading.Thread(target=hold, args=(a_in, a_go))
            tb = threading.Thread(target=hold, args=(b_in, b_go))
            ta.start()
            a_in.wait(30)
            tb.start()
            check(b_in.wait(10), "他のスレッドの起動中でも、次の起動は待たされない")
            a_go.set()
            ta.join(30)
            mid = cl.get_dll_directory()
            b_go.set()
            tb.join(30)
            check(mid == "" and cl.get_dll_directory() == MEI, "重なった起動が全部終わってから元の値へ戻る")

            # 3) 待つ間は戻っている・時間切れ
            seen = []
            th = threading.Thread(target=lambda: seen.append(
                cl.run(CMD + ["-", "3"], capture_output=True, text=True, creationflags=FLAGS)))
            th.start()
            time.sleep(1.5)
            waiting = cl.get_dll_directory()
            alive = th.is_alive()
            th.join(60)
            check(alive and waiting == MEI and seen and seen[0].returncode == 0, "run の終了待ちの間は元の値に戻っている")
            try:
                cl.run(CMD + ["-", "30"], capture_output=True, timeout=1.5, creationflags=FLAGS)
                to = False
            except subprocess.TimeoutExpired:
                to = True
            check(to, "run の時間切れは TimeoutExpired")

        # 4) 配布版でない時は触らない
        with mock.patch.object(cl, "_set_dll_directory") as st:
            r = cl.run(CMD, capture_output=True, text=True, creationflags=FLAGS)
        check(not st.called and MEI in r.stdout, "配布版以外では何もしない")
    finally:
        cl._set_dll_directory(before or None)
else:
    with frozen(), cl.external_launch():
        pass
    check(cl.run([sys.executable, "-c", "print(1)"], capture_output=True).returncode == 0, "Windows 以外でも起動できる")

r = cl.run([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"], input=b"abc", capture_output=True)
check(r.stdout == b"abc", "run: 標準入力を渡せる")
try:
    cl.run([sys.executable, "-c", "raise SystemExit(3)"], check=True)
    ce = None
except subprocess.CalledProcessError as e:
    ce = e.returncode
check(ce == 3, "run: check=True は CalledProcessError")

# 5) 記録用の起動
envx = {"PATH": os.pathsep.join([MEI, "C:\\keep"]), "QT_PLUGIN_PATH": os.path.join(MEI, "x"), "KEEP": "1",
        "_PYI_APPLICATION_HOME_DIR": MEI, "_PYI_ARCHIVE_FILE": "x.exe", "_PYI_PARENT_PROCESS_LEVEL": "1"}
with mock.patch.dict(os.environ, envx, clear=True):
    plain = cl.independent_env()
    with frozen(), mock.patch.object(sys, "_MEIPASS", MEI, create=True):
        ind = cl.independent_env()
    check(dict(os.environ) == envx, "Manager 自身の環境変数は変えない")
check(ind.get("PYINSTALLER_RESET_ENVIRONMENT") == "1" and ind.get("KEEP") == "1"
      and not any(k.startswith("_PYI_") for k in ind) and not any(MEI in v for v in ind.values()),
      "独立した起動の環境変数（%r）" % (sorted(ind),))
check("PYINSTALLER_RESET_ENVIRONMENT" not in plain, "開発版では足さない")

if os.name == "nt":
    calls = []

    def _wait_log(path, word, sec=30):
        t = time.time()
        while time.time() - t < sec:
            s = io.open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
            if word in s:
                return s
            time.sleep(0.1)
        return s

    real_popen = subprocess.Popen

    def fake(cmd, **kw):
        calls.append(kw)
        kw = dict(kw)
        kw["env"] = None
        return real_popen([sys.executable, "-c", "raise SystemExit(7)"], **kw)

    log = os.path.join(work, "freeze.log")
    with frozen(), mock.patch.object(ns, "helper_command", lambda *a: ["x.exe"]), \
            mock.patch.object(cl.subprocess, "Popen", fake):
        ns.capture_async(1, log, "9 秒停止")
    s = _wait_log(log, "戻り値=7")
    check(bool(calls) and (calls[0].get("env") or {}).get("PYINSTALLER_RESET_ENVIRONMENT") == "1",
          "記録用の Manager を独立した環境で起動する")
    check("戻り値=7" in s and s.count("残りコミット") >= 2 and "GB" in s, "失敗した時に戻り値と残りコミットを残す（%r）" % s)

    log2 = os.path.join(work, "freeze2.log")
    with mock.patch.object(ns, "helper_command", lambda *a: [os.path.join(work, "no_such.exe")]):
        ret = ns.capture_async(1, log2, "9 秒停止")
    s = io.open(log2, encoding="utf-8").read() if os.path.isfile(log2) else ""
    check(ret is None and "起動に失敗" in s and "残りコミット" in s, "起動できない時も残す（%r）" % s)

    log3 = os.path.join(work, "freeze3.log")
    slow = real_popen([sys.executable, "-c", "import time; time.sleep(3)"], creationflags=FLAGS)
    ns._watch_helper(slow, log3, timeout=0.5)
    s = io.open(log3, encoding="utf-8").read() if os.path.isfile(log3) else ""
    check("終わらない" in s and "失敗" not in s, "終わらない時も残す（%r）" % s)

# 6) 直接の起動が残っていない
ALLOW = {("core", "child_launch.py")}
bad = []
files = [os.path.join(ROOT, "main.py")]
for top in ("core", "ui"):
    for d, _s, names in os.walk(os.path.join(ROOT, top)):
        files += [os.path.join(d, n) for n in names if n.endswith(".py")]
for fn in files:
    rel = os.path.relpath(fn, ROOT)
    if tuple(rel.split(os.sep)) in ALLOW:
        continue
    for n in ast.walk(ast.parse(io.open(fn, encoding="utf-8-sig").read())):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
            if n.func.value.id in ("subprocess", "_subprocess", "sp") and n.func.attr in (
                    "Popen", "run", "call", "check_call", "check_output"):
                args = ast.dump(n)
                if "'open'" in args or "'xdg-open'" in args:
                    continue                      # macOS / Linux だけの枝
                bad.append("%s:%d" % (rel, n.lineno))
        if isinstance(n, (ast.Import, ast.ImportFrom)) and getattr(n, "module", "") == "subprocess":
            if any(a.name in ("Popen", "run") for a in n.names):
                bad.append("%s:%d" % (rel, n.lineno))
print("直接の起動:", bad, flush=True)
check(all("file_operations.py" in b for b in bad) and len(bad) <= 2,
      "共通の入口を通らない起動は external_app の中の explorer だけ（%r）" % (bad,))

finish(not fails)
