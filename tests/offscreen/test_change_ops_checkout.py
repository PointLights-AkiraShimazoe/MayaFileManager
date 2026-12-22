# -*- coding: utf-8 -*-
"""r163: ファイルを変える操作は全部、保存と同じチェックアウトの確認を通る（2026-12-22）。
名前変更・一括リネーム・移動・削除・読み取り専用の解除・mGear の上書き・表示名の設定。"""
import os, stat, time
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run
from core.compat import QWidget
import core.save_target_guard as sg
import ui.main_window_dcc as mwd
import ui.overwrite_guard as og
import ui.browser_fileops_mixin as fm
import ui.browser_rename_mixin as rm
import ui.batch_rename_dialog as br

b = make_panel()
root = tmpdir()
FAILS, ASKED, EDITS, MSGS = [], [], [], []
ANS = ["co"]
STATE = {}


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def w(p, t="x", ro=True):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)
    if ro:
        os.chmod(p, stat.S_IREAD)
    return p


def wait(fn, t=8.0):
    t0 = time.time()
    while time.time() - t0 < t:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.01)
    return False


def settle(t=0.5):
    wait(lambda: False, t)


def st(tracked=True, others=()):
    return {"tracked": tracked, "others": list(others), "locked": False,
            "have": 1, "head": 1, "head_deleted": False}


class Prov:
    key, p4, available = "p4", "p4", True
    _client_for_dir, _clients = {}, None

    def client_for(self, d):
        return "ws"


def fake_edit(cmd, path):
    EDITS.append(os.path.basename(path))
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    return True, "opened for edit"


def fake_ask(parent, text, info, buttons, on_choice, disabled=()):
    ASKED.append((text, info, list(buttons), list(disabled)))
    on_choice(buttons[{"co": 0, "rw": 1, "no": -1}[ANS[0]]])


def reset(a):
    ANS[0] = a
    ASKED.clear(); EDITS.clear()


def main():
    og._provider = lambda: Prov()
    mwd.ask_choice = fake_ask
    sg.p4_edit_cmd = lambda prov, p: ["p4", "edit", p]
    sg.p4_fstat_cmd = lambda prov, p: ["p4", "-ztag", "fstat", p]
    sg.run_fstat = lambda cmd, p, timeout=8: STATE.get(os.path.basename(p), st())
    sg.run_p4_edit = fake_edit
    for m in (fm, rm, br):
        m.QMessageBox.critical = staticmethod(lambda *a, **k: MSGS.append(a[2]))
        m.QMessageBox.warning = staticmethod(lambda *a, **k: MSGS.append(a[2]) or m.QMessageBox.Yes)
        m.QMessageBox.question = staticmethod(lambda *a, **k: m.QMessageBox.Yes)

    # 名前変更
    for a in ("co", "rw", "no"):
        reset(a); d = os.path.join(root, "ren_" + a)
        p, q = w(os.path.join(d, "a.py")), os.path.join(d, "b.py")
        b._rename_checked(p, q); settle()
        done = os.path.exists(q) and not os.path.exists(p)
        check(len(ASKED) == 1 and done == (a != "no") and EDITS == (["a.py"] if a == "co" else []),
              "名前変更 %s: %r" % (a, ASKED[:1]))
        if a != "no":
            check(os.access(q, os.W_OK), "名前変更 %s: 書き込める" % a)
            b._undo_op(); wait(lambda: os.path.exists(p))
            check(os.path.exists(p) and not os.path.exists(q), "名前変更 %s: Ctrl+Z" % a); settle(0.2)
    check(True and ASKED[0][2] == ["チェックアウトして名前変更", "書き込み可能にして名前変更", "中止"], "名前変更の選択肢 %r" % (ASKED[0][2],))
    # 書き込める・管理外なら聞かない
    reset("no"); d = os.path.join(root, "ren_x"); STATE["u.py"] = st(tracked=False)
    b._rename_checked(w(os.path.join(d, "rw.py"), ro=False), os.path.join(d, "rw2.py"))
    b._rename_checked(w(os.path.join(d, "u.py")), os.path.join(d, "u2.py")); settle()
    check(not ASKED and sorted(os.listdir(d)) == ["rw2.py", "u2.py"], "チェックアウト済み・管理外は聞かない %r" % os.listdir(d))
    # フォルダの名前変更は中のファイルをまとめて 1 回
    reset("co"); d = os.path.join(root, "rd", "F")
    w(os.path.join(d, "1.py")); w(os.path.join(d, "s", "2.py")); w(os.path.join(d, "u.py"))
    b._rename_checked(d, d + "2"); wait(lambda: os.path.isdir(d + "2")); settle(0.2)
    check(os.path.isdir(d + "2") and len(ASKED) == 1 and sorted(EDITS) == ["1.py", "2.py"], "フォルダの名前変更 %r %r" % (EDITS, ASKED[0][:2]))
    # 一括リネーム
    for a in ("no", "co"):
        reset(a); d = os.path.join(root, "batch_" + a)
        ps = [w(os.path.join(d, "p%d.py" % i)) for i in range(3)]
        dlg = br.BatchRenameDialog(ps, parent=None)
        dlg._current_results = [(p, p.replace("p", "p", 1)[:-3] + "_n.py", None) for p in ps]
        dlg._apply_rename(); settle()
        got = sorted(os.listdir(d))
        check(len(ASKED) == 1 and all(n.endswith("_n.py") for n in got) == (a == "co") and len(EDITS) == (3 if a == "co" else 0),
              "一括リネーム %s %r" % (a, got))
        dlg.close()
    # 移動（D&D・切り取り→貼り付け）
    for via in ("drop", "paste"):
        for a in ("no", "co"):
            reset(a); d = os.path.join(root, "mv_%s_%s" % (via, a)); B = os.path.join(d, "B"); os.makedirs(B)
            p = w(os.path.join(d, "A", "m.py"))
            if via == "drop":
                b._on_files_dropped([p], B, "move")
            else:
                b._transfer_with_progress([p], B, True, "移動")
            settle(0.7)
            check(len(ASKED) == 1 and os.path.exists(os.path.join(B, "m.py")) == (a == "co") and os.path.exists(p) == (a == "no"),
                  "移動 %s %s" % (via, a))
    # コピーは元を変えないので聞かない
    reset("no"); d = os.path.join(root, "cp"); B = os.path.join(d, "B"); os.makedirs(B)
    b._transfer_with_progress([w(os.path.join(d, "A", "c.py"))], B, False, "貼り付け"); settle(0.7)
    check(not ASKED and os.listdir(B) == ["c.py"], "コピーでは聞かない")
    # 削除
    for a in ("no", "co"):
        reset(a); p = w(os.path.join(root, "del_" + a, "d.py"), "D")
        b._delete_confirm([p]); settle(0.8)
        check(len(ASKED) == 1 and os.path.exists(p) == (a == "no"), "削除 %s %r" % (a, ASKED[0][2]))
    b._undo_op(); wait(lambda: os.path.exists(p))
    check(os.path.exists(p), "削除を Ctrl+Z")
    # 読み取り専用の解除
    for a in ("no", "co"):
        reset(a); p = w(os.path.join(root, "attr_" + a, "t.py")); hit = []
        og.ensure_changeable(b, [p], "attr", lambda g: hit.append("go"), lambda: hit.append("no")); settle()
        check(hit == (["go"] if a == "co" else ["no"]) and os.access(p, os.W_OK) == (a == "co"), "読み取り専用の解除 %s %r" % (a, ASKED[0][2]))
    # mGear: 選んだ .sgt への上書き書き出し
    from core import dcc_tool_actions as dta
    act = next(x for x in dta.ACTIONS if x["id"] == "mgear_export_template_overwrite")
    writers = [x["id"] for x in dta.ACTIONS if x.get("exts") and "export" in x["id"]]
    check(all(next(y for y in dta.ACTIONS if y["id"] == i).get("writes") for i in writers), "書き出しの道具には writes の印 %r" % writers)
    sent, asked = [], []

    class Host:
        _send_tool_action = mwd.MainWindowDccMixin._send_tool_action

        def _ask_readonly_then(self, path, proceed, **k):
            asked.append(path)
            if ANS[0] == "co":
                fake_edit(None, path)
                proceed()

        def _maya_send_or_prompt(self, code, label, log=None):
            sent.append(label)
            return False
    for a in ("no", "co"):
        reset(a); sent.clear(); asked.clear()
        p = w(os.path.join(root, "mg_" + a, "g.sgt"))
        Host()._send_tool_action(act, [p], "mGear")
        check(asked == [p] and bool(sent) == (a == "co"), "mGear ガイドの上書き %s" % a)
    imp = next(x for x in dta.ACTIONS if x["id"] == "mgear_import_template")
    sent.clear(); asked.clear()
    Host()._send_tool_action(imp, [w(os.path.join(root, "mg_i", "g.sgt"))], "mGear")
    check(sent and not asked, "インポートでは聞かない")

    # 表示名の設定
    class Win(QWidget):
        got = []

        def _ask_readonly_then(self, path, proceed, declined=None, **k):
            self.got.append(path)
            (proceed if ANS[0] == "co" else declined or (lambda: None))()
    win = Win(); hit = []
    p = w(os.path.join(root, "dn", ".mfm_display_names.json"))
    ANS[0] = "co"; og.guard_save(QWidget(win), p, lambda: hit.append(1))
    ANS[0] = "no"; og.guard_save(QWidget(win), p, lambda: hit.append(1), lambda: hit.append("no"))
    check(hit == [1, "no"] and win.got == [p, p], "表示名の設定も確認を通る")
    # Perforce が無い環境では、待たずにそのまま行う
    og._provider = lambda: None
    reset("no"); p = w(os.path.join(root, "nop4", "a.py")); b._rename_checked(p, p + "x")
    check(not ASKED and os.path.exists(p + "x"), "Perforce が無ければ今までどおりすぐ行う")
    from core import file_locks
    settle(0.3)
    check(not MSGS or all("削除" in str(m) for m in MSGS), "エラーの窓が出ていない %r" % MSGS)
    check(not file_locks.busy_paths(), "場所の予約が残っていない")
    finish(not FAILS)


run(main, delay=300, timeout=110000)
