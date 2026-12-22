# -*- coding: utf-8 -*-
"""r159: 上書きの Undo / Redo を «実際の操作経路» で確かめる（ユーザー報告 2026-12-22）。

  「Undo で戻ると、元のファイルになるのではなく、消えました。…Redo で復活はしましたが、
    コピー後のデータが戻っただけで、コピーの上書きが元に戻ったことにはなりませんでした。」

D&D・貼り付け × コピー・移動 × ファイル・フォルダ × 読み取り専用の有無 で、
  上書き → Ctrl+Z（_undo_op）→ 元のデータ／Ctrl+Y（_redo_op）→ 上書き後のデータ
を、パネルの Undo 経路そのもので確かめる。"""
import os, stat, time
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run, QTimer
from core.file_operations import CONFLICT_OVERWRITE
from core.undo_stack import get_undo_stack

b = make_panel()
root = tmpdir()
FAILS = []
MSGS = []
import ui.browser_fileops_mixin as _fm
# エラーのダイアログ（モーダル）で止まらないように、出た文面を記録する
_fm.QMessageBox.warning = staticmethod(lambda *a, **k: MSGS.append(a[2] if len(a) > 2 else a))
_fm.QMessageBox.critical = staticmethod(lambda *a, **k: MSGS.append(a[2] if len(a) > 2 else a))
_LOG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                         "mfm_overwrite_undo.log"), "w", encoding="utf-8")


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def r(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def ro(path):
    os.chmod(path, stat.S_IREAD)


class _Dlg:
    def __init__(self, *a, **k):
        pass

    def exec_(self):
        return 1
    exec = exec_

    def choice(self):
        return CONFLICT_OVERWRITE

    def apply_to_all(self):
        return True


def wait(fn, t=8.0):
    t0 = time.time()
    while time.time() - t0 < t:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.02)
    return False


def idle():
    return wait(lambda: not b.findChildren(type(b).__mro__[0]) or True, 0.3)


def check(cond, msg):
    line = ("OK   " if cond else "FAIL ") + msg
    print(line)
    _LOG.write(line + "\n")
    while MSGS:
        m = "     dialog: %s" % (MSGS.pop(0),)
        print(m); _LOG.write(m + "\n")
    _LOG.flush()
    if not cond:
        FAILS.append(msg)


def scenario(name, via, move, folder, readonly):
    d = os.path.join(root, name)
    A = os.path.join(d, "A"); B = os.path.join(d, "B")
    if folder:
        w(os.path.join(A, "F", "x.txt"), "NEW"); w(os.path.join(A, "F", "only_new.txt"), "n")
        w(os.path.join(B, "F", "x.txt"), "OLD"); w(os.path.join(B, "F", "only_old.txt"), "o")
        src = os.path.join(A, "F"); tgt = os.path.join(B, "F", "x.txt")
        if readonly:
            ro(tgt); ro(os.path.join(A, "F", "x.txt"))
    else:
        w(os.path.join(A, "s.py"), "NEW"); w(os.path.join(B, "s.py"), "OLD")
        src = os.path.join(A, "s.py"); tgt = os.path.join(B, "s.py")
        if readonly:
            ro(tgt); ro(src)
    st = get_undo_stack()
    n0 = len(st._undo)
    if via == "drop":
        b._on_files_dropped([src], B, "move" if move else "copy")
    else:
        b._transfer_with_progress([src], B, move, "移動" if move else "コピー")
    ok = wait(lambda: r(tgt) == "NEW" and len(st._undo) == n0 + 1)
    check(ok, "%s: 上書き後は新しいデータ（%r）" % (name, r(tgt)))
    check(sorted(os.listdir(B)) == (["F"] if folder else ["s.py"]), "%s: 連番ができない %r" % (name, os.listdir(B)))
    # Undo
    b._undo_op()
    ok = wait(lambda: r(tgt) == "OLD")
    check(ok, "%s: Ctrl+Z で元のデータに戻る（%r）" % (name, r(tgt)))
    if folder:
        check(r(os.path.join(B, "F", "only_old.txt")) == "o", "%s: 既存だけのファイルは残る" % name)
        check(not os.path.exists(os.path.join(B, "F", "only_new.txt")), "%s: 持ち込んだファイルは消える" % name)
    if move:
        check(r(os.path.join(A, "F", "x.txt") if folder else src) == "NEW", "%s: 移動元も元どおり" % name)
    else:
        check(r(os.path.join(A, "F", "x.txt") if folder else src) == "NEW", "%s: コピー元はそのまま" % name)
    # Redo
    b._redo_op()
    ok = wait(lambda: r(tgt) == "NEW")
    check(ok, "%s: Ctrl+Y で上書き後に戻る（%r）" % (name, r(tgt)))
    # もう一度 Undo（往復しても消えない）
    b._undo_op()
    ok = wait(lambda: r(tgt) == "OLD")
    check(ok, "%s: 2 回目の Ctrl+Z でも元のデータ（%r）" % (name, r(tgt)))


def main():
    import ui.conflict_dialog as cd
    cd.ConflictDialog = _Dlg
    # 読み取り専用の上書きは確認が出る（r162）→ «書き込み可能にして上書き»
    import ui.main_window_dcc as mwd
    mwd.ask_choice = lambda _p, _t, _i, btns, cb, disabled=(): cb(btns[-2])
    i = 0
    for via in ("drop", "paste"):
        for move in (False, True):
            for folder in (False, True):
                for readonly in (False, True):
                    i += 1
                    scenario("%s_%s_%s_%s" % (via, "mv" if move else "cp",
                                              "dir" if folder else "file",
                                              "ro" if readonly else "rw"),
                             via, move, folder, readonly)
    finish(not FAILS)


run(main, timeout=170000)
