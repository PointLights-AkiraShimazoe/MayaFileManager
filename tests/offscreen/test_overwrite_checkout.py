# -*- coding: utf-8 -*-
"""r162: D&D・貼り付け・解凍の «上書き» も、保存と同じチェックアウトの確認を通る
（ユーザー指示 2026-12-22「保存という機能として他すべてが統一仕様」）。"""
import os, stat, time, zipfile
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run
from core.file_operations import CONFLICT_OVERWRITE
from core.undo_stack import get_undo_stack
import core.save_target_guard as sg
import ui.conflict_dialog as cd
import ui.main_window_dcc as mwd
import ui.browser_fileops_mixin as fm
import ui.archive_column as ac

b = make_panel()
root = tmpdir()
FAILS, ASKED, EDITS, MSGS = [], [], [], []
ANSWER = ["co"]
STATE = {}          # ファイル名 → fstat の状態
CO_OK = [True]


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def w(p, t, ro=False):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)
    if ro:
        os.chmod(p, stat.S_IREAD)


def r(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def wait(fn, t=8.0):
    t0 = time.time()
    while time.time() - t0 < t:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.01)
    return False


def settle(t=0.6):
    wait(lambda: False, t)


class Dlg:
    def __init__(self, *a, **k):
        pass

    def exec_(self):
        return 1
    exec = exec_

    def choice(self):
        return CONFLICT_OVERWRITE

    def apply_to_all(self):
        return True


def st(tracked=True, others=(), locked=False):
    return {"tracked": tracked, "others": list(others), "locked": locked,
            "have": 1, "head": 1, "head_deleted": False}


def fake_edit(cmd, path):
    EDITS.append(os.path.basename(path))
    if not CO_OK[0]:
        return False, "no permission"
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    return True, "opened for edit"


def fake_ask(parent, text, info, buttons, on_choice, disabled=()):
    ASKED.append((text, info, list(buttons), list(disabled)))
    ans = ANSWER.pop(0) if len(ANSWER) > 1 else ANSWER[0]
    pick = {"co": 0, "rw": 1, "no": -1}[ans]
    if ans == "rw" and len(buttons) == 2:
        pick = 0
    on_choice(buttons[pick])


def case(name, via, answer, move=False, names=("s.py",), src_ro=True, dst_ro=True, folder=False):
    A, B = os.path.join(root, name, "A"), os.path.join(root, name, "B")
    sub = "F" if folder else ""
    for n in names:
        w(os.path.join(A, sub, n), "NEW", src_ro)
        w(os.path.join(B, sub, n), "OLD", dst_ro)
    ASKED.clear(); EDITS.clear(); ANSWER[:] = list(answer)
    srcs = [os.path.join(A, "F")] if folder else [os.path.join(A, n) for n in names]
    if via == "drop":
        b._on_files_dropped(srcs, B, "move" if move else "copy")
    else:
        b._transfer_with_progress(srcs, B, move, "貼り付け")
    return [os.path.join(B, sub, n) for n in names]


def main():
    cd.ConflictDialog = Dlg
    mwd.ask_choice = fake_ask
    fm.QMessageBox.critical = staticmethod(lambda *a, **k: MSGS.append(a[2]))
    sg.p4_edit_cmd = lambda prov, p: ["p4", "edit", p]
    sg.p4_fstat_cmd = lambda prov, p: ["p4", "-ztag", "fstat", p]
    sg.run_fstat = lambda cmd, p, timeout=8: STATE.get(os.path.basename(p), st())
    sg.run_p4_edit = fake_edit
    us = get_undo_stack()

    for via in ("drop", "paste"):
        for move in (False, True):
            k = "%s %s" % (via, "移動" if move else "コピー")
            t = case("co_%s_%d" % (via, move), via, ["co"], move)[0]
            wait(lambda: r(t) == "NEW"); settle(0.3)
            check(r(t) == "NEW" and EDITS == ["s.py"] and len(ASKED) == 1, k + ": チェックアウトして上書き %r" % (EDITS,))
            check(os.access(t, os.W_OK), k + ": 上書き後も書き込める")
            b._undo_op(); wait(lambda: r(t) == "OLD")
            check(r(t) == "OLD", k + ": Ctrl+Z で元の中身"); settle(0.2)
    check(ASKED[0][2] == ["チェックアウトして上書き", "書き込み可能にして上書き", "中止"]
          and "チェックアウトされていません" in ASKED[0][0], "文面と選択肢 %r" % (ASKED[0],))
    t = case("rw", "paste", ["rw"])[0]
    wait(lambda: r(t) == "NEW"); settle(0.2)
    check(r(t) == "NEW" and not EDITS and os.access(t, os.W_OK), "書き込み可能にして上書き")
    n0 = len(us._undo)
    t = case("no", "drop", ["no"])[0]; settle()
    check(r(t) == "OLD" and not EDITS and not os.access(t, os.W_OK) and len(us._undo) == n0, "中止なら何もしない")
    t = case("plain", "paste", ["no"], dst_ro=False)[0]
    wait(lambda: r(t) == "NEW")
    check(r(t) == "NEW" and not ASKED, "書き込めるファイルには聞かない")
    # 他の人がチェックアウト中 → チェックアウトは押せない
    STATE["o.py"] = st(others=["tanaka@ws"])
    t = case("other", "drop", ["rw"], names=("o.py",))[0]
    wait(lambda: r(t) == "NEW")
    check(ASKED[0][3] == ["チェックアウトして上書き"] and "tanaka" in ASKED[0][0] and r(t) == "NEW", "他の人がチェックアウト中 %r" % (ASKED[0],))
    # 管理外 → チェックアウトを出さない
    STATE["u.py"] = st(tracked=False)
    t = case("untracked", "drop", ["rw"], names=("u.py",))[0]
    wait(lambda: r(t) == "NEW")
    check(ASKED[0][2] == ["読み取り専用を解除して上書き", "中止"] and r(t) == "NEW", "管理外の読み取り専用 %r" % (ASKED[0][2],))
    # 複数・フォルダ: まとめて 1 回
    for folder in (False, True):
        ts = case("many_%d" % folder, "drop", ["co"], names=("a.py", "o.py", "u.py"), folder=folder)
        wait(lambda: all(r(x) == "NEW" for x in ts)); settle(0.2)
        check(len(ASKED) == 1 and EDITS == ["a.py"] and all(r(x) == "NEW" and os.access(x, os.W_OK) for x in ts),
              "複数はまとめて 1 回（フォルダ=%s） %r" % (folder, ASKED[0][:2]))
    # チェックアウト失敗 → 聞き直す
    CO_OK[0] = False
    t = case("cofail", "drop", ["co", "no"])[0]; settle()
    check(len(ASKED) == 2 and "できませんでした" in ASKED[1][0] and r(t) == "OLD", "チェックアウト失敗なら聞き直す %r" % (ASKED[-1],))
    CO_OK[0] = True
    # 解凍
    arc = os.path.join(root, "p.zip")
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("F/z.py", "NEW")
    d = os.path.join(root, "zd")
    t = os.path.join(d, "F", "z.py"); w(t, "OLD", True)
    ASKED.clear(); EDITS.clear(); ANSWER[:] = ["no"]
    ac._extract_all(b, arc, d, None); settle(1.2)
    check(r(t) == "OLD" and len(ASKED) == 1, "解凍: 中止なら何もしない")
    ANSWER[:] = ["co"]
    ac._extract_all(b, arc, d, None); wait(lambda: r(t) == "NEW"); settle(0.3)
    check(r(t) == "NEW" and EDITS == ["z.py"], "解凍: チェックアウトして上書き")
    check(sorted(os.listdir(d)) == ["F"] and not [x for x in os.listdir(root) if x.startswith(".mfm_")], "解凍: 一時フォルダが残らない")
    check(not MSGS, "エラーの窓が出ていない %r" % MSGS)
    from core import file_locks
    check(not file_locks.busy_paths(), "場所の予約が残っていない")
    finish(not FAILS)


run(main, delay=300, timeout=110000)
