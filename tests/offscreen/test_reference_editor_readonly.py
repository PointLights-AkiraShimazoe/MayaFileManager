# -*- coding: utf-8 -*-
"""2026-12-22: リファレンスエディタの «上書き保存» も、他の保存と同じく読み取り専用
（Perforce 未チェックアウト等）なら Manager の共通の窓（_ask_readonly_then）で聞く。"""
import os, stat
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run
from core.compat import QWidget

FAILS = []


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


MA = ('//Maya ASCII 2026 scene\nrequires maya "2026";\n'
      'file -rdi 1 -ns "bag" -rfn "bagRN" -typ "mayaBinary" "D:/x/Bag.mb";\n'
      'file -r -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/x/Bag.mb";\n'
      'createNode reference -n "bagRN";\n')


class Host(QWidget):
    """MainWindow の代わり。呼ばれたら記録し、choice に応じて処置する。"""
    choice = "rw"

    def __init__(self):
        super().__init__()
        self.calls = []

    def _ask_readonly_then(self, path, proceed, note="", **k):
        self.calls.append((path, note))
        if Host.choice == "rw":
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            proceed()


def make(d):
    p = os.path.join(d, "shot.ma")
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(MA)
    os.chmod(p, stat.S_IREAD)
    return p


def step():
    import ui.reference_editor as re_mod
    from ui.reference_editor import ReferenceEditor
    re_mod.QMessageBox.question = staticmethod(lambda *a, **k: re_mod.QMessageBox.Yes)
    crit = []
    re_mod.QMessageBox.critical = staticmethod(lambda *a, **k: crit.append(a))
    host = Host()
    d = tmpdir()
    # 1) 書き込み可能にして保存 → 書き込まれる
    p = make(d)
    ed = ReferenceEditor(parent=host, ma_file_path=p, run_open=lambda *a: None)
    ed._ops[0]["delete"] = True
    ed._apply_to_file()
    check(len(host.calls) == 1 and host.calls[0][0] == p, "読み取り専用なら共通の窓で聞く")
    with open(p, encoding="utf-8") as f:
        check("bagRN" not in f.read(), "選んだら保存される")
    check(not crit, "エラーにならない %r" % crit)
    check(os.access(p + ".mfm_bak", os.W_OK), "控え（.mfm_bak）は書き込み可能（次の保存を妨げない）")
    ed._discard_ok = True
    ed.close()
    # 2) 保存しない → ファイルは変わらない
    d2 = tmpdir()
    p2 = make(d2)
    Host.choice = "no"
    host.calls.clear()
    ed = ReferenceEditor(parent=host, ma_file_path=p2, run_open=lambda *a: None)
    ed._ops[0]["delete"] = True
    ed._apply_to_file()
    with open(p2, encoding="utf-8") as f:
        check(f.read() == MA and host.calls, "«保存しない» ならファイルに触らない")
    check(not os.path.exists(p2 + ".mfm_bak"), "控えも作らない")
    ed._discard_ok = True
    ed.close()
    # 3) 書き込めるファイルは聞かずに保存（従来どおり）
    os.chmod(p2, stat.S_IWRITE | stat.S_IREAD)
    host.calls.clear()
    ed = ReferenceEditor(parent=host, ma_file_path=p2, run_open=lambda *a: None)
    ed._ops[0]["delete"] = True
    ed._apply_to_file()
    with open(p2, encoding="utf-8") as f:
        check("bagRN" not in f.read() and not host.calls, "書き込めるファイルは聞かずに保存")
    ed._discard_ok = True
    ed.close()
    # 4) MainWindow 側に共通の窓があること
    from ui.main_window_dcc import MainWindowDccMixin
    check(hasattr(MainWindowDccMixin, "_ask_readonly_then"), "MainWindow に共通の窓がある")
    finish(not FAILS)


run(step, delay=300)
