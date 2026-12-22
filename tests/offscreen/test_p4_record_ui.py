# -*- coding: utf-8 -*-
"""r164: 画面の操作（名前変更・一括リネーム・移動・削除・Ctrl+Z / Y）が Perforce の記録に
つながっている。普段は記録の係を差し替えて «いつ・何を» を見る。MFM_P4_BIN があれば本物の
p4d（空の試験用サーバー）で結果まで見る。"""
import os, stat, subprocess, time
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run
import core.p4_record as pr
import ui.main_window_dcc as mwd
import ui.overwrite_guard as og
import ui.browser_fileops_mixin as fm
import ui.browser_rename_mixin as rm
import ui.batch_rename_dialog as br

b = make_panel()
root = os.path.realpath(tmpdir())
FAILS, CALLS, MSGS, REP = [], [], [], []


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def wait(fn, t=15.0):
    t0 = time.time()
    while time.time() - t0 < t:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.01)
    return False


def w(p, ro=True):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(p)
    if ro:
        os.chmod(p, stat.S_IREAD)
    return p


class Prov:
    key, p4, available = "p4", "p4", True
    _client_for_dir, _clients = {}, None

    def client_for(self, d):
        return "ws"


class Rec:
    def __init__(self, paths):
        self.paths = paths

    def submit(self, what, *a):
        CALLS.append((what, a[0] if a else None))


def fake_capture(prov, paths):
    CALLS.append(("capture", [os.path.exists(p) for p in paths]))
    return Rec(paths)


def quiet():
    for m in (fm, rm, br):
        m.QMessageBox.critical = staticmethod(lambda *a, **k: MSGS.append(a[2]))
        m.QMessageBox.warning = staticmethod(lambda *a, **k: MSGS.append(a[2]) or m.QMessageBox.Yes)
        m.QMessageBox.question = staticmethod(lambda *a, **k: m.QMessageBox.Yes)


def stubbed():
    og._provider = lambda: Prov()
    real, pr.capture = pr.capture, fake_capture

    def step(name, act, done, want):
        CALLS.clear()
        act()
        wait(done); wait(lambda: len(CALLS) >= 2, 3)
        check(done() and CALLS == [("capture", [True] * len(CALLS[0][1])), ("apply", want)], "%s %r" % (name, CALLS))
        CALLS.clear(); b._undo_op(); wait(lambda: CALLS, 5)
        check(CALLS == [("undo", None)], "%s: Ctrl+Z" % name); wait(lambda: False, 0.3)
        CALLS.clear(); b._redo_op(); wait(lambda: CALLS, 5)
        check(CALLS == [("redo", None)], "%s: Ctrl+Y" % name); wait(lambda: False, 0.3)
    d = os.path.join(root, "stub")
    p, q = w(d + "/a.py", ro=False), d + "/b.py"
    step("名前変更", lambda: b._rename_checked(p, q), lambda: os.path.exists(q), [(p, q)])
    B = os.path.join(d, "B"); os.makedirs(B)
    for via in ("drop", "paste"):
        m = w(os.path.join(d, via + ".py"), ro=False); t = os.path.join(B, via + ".py")
        step("移動 " + via, (lambda: b._on_files_dropped([m], B, "move")) if via == "drop" else
             (lambda: b._transfer_with_progress([m], B, True, "移動")), lambda: os.path.exists(t), [(m, t)])
    x = w(os.path.join(d, "x.py"), ro=False)
    step("削除", lambda: b._delete_confirm([x]), lambda: not os.path.exists(x), [(x, None)])
    CALLS.clear()
    ps = [w(os.path.join(d, "n", "p%d.py" % i), ro=False) for i in range(2)]
    dlg = br.BatchRenameDialog(ps, parent=None)
    dlg._current_results = [(p, p[:-3] + "_n.py", None) for p in ps]
    dlg._apply_rename(); wait(lambda: len(CALLS) >= 2, 5)
    check([c[0] for c in CALLS] == ["capture", "apply"] and sorted(CALLS[1][1]) == [(p, p[:-3] + "_n.py") for p in ps], "一括リネーム")
    dlg.close()
    # コピーでは記録しない
    CALLS.clear(); b._transfer_with_progress([ps[0][:-3] + "_n.py"], B, False, "貼り付け"); wait(lambda: False, 0.8)
    check(not CALLS, "コピーでは記録しない %r" % CALLS)
    pr.capture = real


def live(BIN):
    from core.integrations.base import norm
    from core.integrations.p4_provider import P4Provider
    R = os.path.join(root, "live"); W = R + "/ws"; os.makedirs(W); os.makedirs(R + "/srv")
    os.environ.update(P4PORT="rsh:%s/p4d -r %s/srv -L log -i" % (BIN, R), P4USER="me", P4CLIENT="c1", HOME=R)
    subprocess.run([BIN + "/p4d", "-r", R + "/srv", "-xu"], capture_output=True)

    def p4(*a, inp=None):
        r = subprocess.run([BIN + "/p4", "-d", W, *a], capture_output=True, text=True, errors="replace", input=inp, cwd=W)
        return r.stdout + r.stderr

    def opened():
        return sorted(ln.split("//depot/")[1].split(" default")[0].split("#")[0] + ln.split(" -", 1)[1].split(" default")[0]
                      for ln in p4("opened").splitlines() if ln.startswith("//"))
    p4("client", "-i", inp="\n".join("Root: " + W if x.startswith("Root:") else x for x in p4("client", "-o").splitlines()))
    for f in ("a.txt", "b.txt", "c.txt", "s/1.txt", "s/2.txt"):
        w(os.path.join(W, f), ro=False); p4("add", f)
    p4("submit", "-d", "i")
    pv = P4Provider(); pv.p4 = BIN + "/p4"; pv.available = True; pv._conn_args = []
    pv._clients = [(norm(W), "c1", W)]; pv.info = {"unicode": False}; pv._info_tried = True
    pv.report = lambda ok, m: REP.append(m)
    og._provider = lambda: pv
    asked = []
    mwd.ask_choice = lambda parent, text, info, buttons, cb, disabled=(): (asked.append(text), cb(buttons[0]))
    os.symlink(W, R + "/link")

    def step(name, act, want, before=None):
        n0 = len(asked); act()
        ok = wait(lambda: opened() == want)
        check(ok and len(asked) == n0 + 1, "本物: %s %r 聞いた=%d" % (name, "" if ok else opened(), len(asked) - n0))
        b._undo_op(); old = before
        ok = wait(lambda: opened() == old)
        check(ok, "本物: %s Ctrl+Z %r" % (name, "" if ok else opened())); wait(lambda: False, 0.3)
        b._redo_op(); ok = wait(lambda: opened() == want)
        check(ok, "本物: %s Ctrl+Y %r" % (name, "" if ok else opened())); wait(lambda: False, 0.3)
        p4("revert", "//..."); subprocess.run("rm -rf %s/*" % W, shell=True); p4("sync", "-f", "//...")
    for base in (W, R + "/link"):
        k = "" if base == W else "（リンク越し）"
        step("名前変更" + k, lambda: b._rename_checked(base + "/a.txt", base + "/z.txt"),
             ["a.txt move/delete", "z.txt move/add"], ["a.txt edit"])
        step("フォルダの名前変更" + k, lambda: b._rename_checked(base + "/s", base + "/t"),
             ["s/1.txt move/delete", "s/2.txt move/delete", "t/1.txt move/add", "t/2.txt move/add"], ["s/1.txt edit", "s/2.txt edit"])
        step("移動" + k, lambda: b._on_files_dropped([base + "/a.txt"], base + "/s", "move"),
             ["a.txt move/delete", "s/a.txt move/add"], ["a.txt edit"])
        step("削除" + k, lambda: b._delete_confirm([base + "/a.txt", base + "/s"]),
             ["a.txt delete", "s/1.txt delete", "s/2.txt delete"], ["a.txt edit", "s/1.txt edit", "s/2.txt edit"])
    # 続けて 2 回（前の記録が終わる前に次の操作）
    b._rename_checked(W + "/a.txt", W + "/a1.txt"); wait(lambda: os.path.exists(W + "/a1.txt"))
    b._rename_checked(W + "/a1.txt", W + "/a2.txt")
    check(wait(lambda: opened() == ["a.txt move/delete", "a2.txt move/add"]), "本物: 続けて 2 回の名前変更 %r" % opened())
    b._undo_op(); wait(lambda: os.path.exists(W + "/a1.txt")); wait(lambda: False, 0.3); b._undo_op()
    check(wait(lambda: opened() == ["a.txt edit"]), "本物: 2 回とも Ctrl+Z %r" % opened())
    check("submitted" in p4("submit", "-d", "x") or "No files" in p4("opened"), "本物: 最後にサブミットできる")


def main():
    quiet()
    stubbed()
    BIN = os.environ.get("MFM_P4_BIN", "")
    if BIN and os.name != "nt" and os.path.exists(BIN + "/p4d"):
        live(BIN)
    check(not REP, "記録の失敗は出ていない %r" % REP)
    check(not MSGS or all("削除" in str(m) for m in MSGS), "エラーの窓が出ていない %r" % MSGS)
    finish(not FAILS)


run(main, delay=300, timeout=200000)
