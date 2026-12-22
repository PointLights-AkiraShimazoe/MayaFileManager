# -*- coding: utf-8 -*-
"""r158: 同名衝突で «選んだボタン» と «結果» が必ず一致すること（全経路）。

ユーザー報告（2026-12-21）「D&D でコピー先に同名ファイルがあって、上書きを選んだのに、
別名でコピーされました」。コピーが衝突の決定を無視して常に連番にしていた。
コア（copy_items / move_items）× 上書き／名前を変えて／スキップ、自分自身の上への
コピー・移動、フォルダの統合、上書きの Undo（置き換えた既存が戻る）、
UI（D&D・貼り付け）でダイアログの選択がそのまま効くこと、を確かめる。"""
import os
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run, QTimer
from core.file_operations import (copy_items, move_items, CONFLICT_OVERWRITE,
                                  CONFLICT_RENAME, CONFLICT_SKIP)
from core.undo_stack import CopyOp, MoveOp, ReplaceBackup

b = make_panel()
root = tmpdir()
import ui.browser_fileops_mixin as _fm
DIALOGS = []
# エラーのダイアログ（モーダル）で止まらないように、出た文面を記録する
_fm.QMessageBox.warning = staticmethod(lambda *a, **k: (DIALOGS.append(a[2:3]), print("dialog:", a[2:3])))
_fm.QMessageBox.critical = staticmethod(lambda *a, **k: (DIALOGS.append(a[2:3]), print("dialog:", a[2:3])))


def w(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def r(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None     # 上書きの途中（既存を退避した直後）は一瞬無い


def fresh(name):
    d = os.path.join(root, name)
    A = os.path.join(d, "A"); B = os.path.join(d, "B")
    os.makedirs(A); os.makedirs(B)
    return A, B


def test_copy_core():
    A, B = fresh("c1")
    w(os.path.join(A, "a.ma"), "new"); w(os.path.join(B, "a.ma"), "old")
    # 上書き
    pairs = []
    res = copy_items([os.path.join(A, "a.ma")], B, pairs=pairs,
                     conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert res == [os.path.join(B, "a.ma")], res
    assert r(os.path.join(B, "a.ma")) == "new"
    assert sorted(os.listdir(B)) == ["a.ma"], os.listdir(B)   # 連番が出来ていない
    assert r(os.path.join(A, "a.ma")) == "new"                  # 元はそのまま
    # スキップ
    w(os.path.join(B, "a.ma"), "old")
    res = copy_items([os.path.join(A, "a.ma")], B,
                     conflict_cb=lambda s, d: CONFLICT_SKIP)
    assert res == [] and r(os.path.join(B, "a.ma")) == "old" and os.listdir(B) == ["a.ma"]
    # 名前を変えて
    res = copy_items([os.path.join(A, "a.ma")], B,
                     conflict_cb=lambda s, d: CONFLICT_RENAME)
    assert len(res) == 1 and res[0] != os.path.join(B, "a.ma")
    assert r(os.path.join(B, "a.ma")) == "old" and r(res[0]) == "new"
    # 決定なし（従来どおり連番）
    res2 = copy_items([os.path.join(A, "a.ma")], B)
    assert res2[0] not in (os.path.join(B, "a.ma"), res[0])
    print("copy core (overwrite/skip/rename/default): OK")


def test_self_copy_and_move():
    A, _ = fresh("c2")
    w(os.path.join(A, "s.ma"), "me")
    # 同じフォルダへコピー + 上書き → 自分を消さずに連番
    res = copy_items([os.path.join(A, "s.ma")], A,
                     conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert r(os.path.join(A, "s.ma")) == "me"
    assert len(res) == 1 and res[0] != os.path.join(A, "s.ma") and r(res[0]) == "me"
    # 同じフォルダへ移動 + 上書き → 何もしない（消えない）
    res = move_items([os.path.join(A, "s.ma")], A,
                     conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert res == [] and r(os.path.join(A, "s.ma")) == "me"
    print("self copy/move never destroys: OK")


def test_folder_merge_copy():
    A, B = fresh("c3")
    w(os.path.join(A, "F", "x.txt"), "newx"); w(os.path.join(A, "F", "sub", "y.txt"), "y")
    w(os.path.join(B, "F", "x.txt"), "oldx"); w(os.path.join(B, "F", "keep.txt"), "k")
    pairs = []
    copy_items([os.path.join(A, "F")], B, pairs=pairs,
               conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert r(os.path.join(B, "F", "x.txt")) == "newx"
    assert r(os.path.join(B, "F", "keep.txt")) == "k"
    assert r(os.path.join(B, "F", "sub", "y.txt")) == "y"
    assert sorted(os.listdir(B)) == ["F"]
    # Undo の対象は «作ったもの» だけ（既存の F・keep.txt を消さない）
    dsts = [d for _s, d in pairs]
    assert os.path.join(B, "F") not in dsts, dsts
    print("folder overwrite = merge (copy): OK")


def test_overwrite_undo_restores():
    A, B = fresh("c4")
    w(os.path.join(A, "a.ma"), "new"); w(os.path.join(B, "a.ma"), "old")
    bk = ReplaceBackup(); pairs = []
    copy_items([os.path.join(A, "a.ma")], B, pairs=pairs, replace_cb=bk,
               conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert r(os.path.join(B, "a.ma")) == "new"
    op = bk.wrap(CopyOp(pairs))
    op.undo()
    assert r(os.path.join(B, "a.ma")) == "old", "上書き前のファイルが戻っていない"
    op.redo()
    assert r(os.path.join(B, "a.ma")) == "new"
    op.dispose()
    # 移動の上書きも
    A, B = fresh("c5")
    w(os.path.join(A, "m.ma"), "new"); w(os.path.join(B, "m.ma"), "old")
    bk = ReplaceBackup(); pairs = []
    move_items([os.path.join(A, "m.ma")], B, pairs=pairs, replace_cb=bk,
               conflict_cb=lambda s, d: CONFLICT_OVERWRITE)
    assert r(os.path.join(B, "m.ma")) == "new" and not os.path.exists(os.path.join(A, "m.ma"))
    op = bk.wrap(MoveOp(pairs)); op.undo()
    assert r(os.path.join(B, "m.ma")) == "old" and r(os.path.join(A, "m.ma")) == "new"
    op.dispose()
    print("overwrite undo restores replaced file (copy/move): OK")


def test_loops_and_counting():
    """r158: 貼り付けが «進捗の画面のまま動かない»。祖先へ戻るリンクで数え終わらない／
    自分の中へのコピーで写し終わらない、を止める。数えている間も知らせ・キャンセルが効く。"""
    from core.file_operations import count_entries, FileOperationError
    A, B = fresh("loop")
    w(os.path.join(A, "F", "sub", "a.txt"), "a")
    link = os.path.join(A, "F", "sub", "back")
    made = False
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(os.path.join(A, "F"), link)
        else:
            os.symlink(os.path.join(A, "F"), link, target_is_directory=True)
        made = True
    except Exception as e:
        print("link skip:", e)
    seen = []
    n = count_entries([os.path.join(A, "F")], lambda i, z: seen.append((i, z)))
    assert n < 50, ("祖先へ戻るリンクを辿って数え続けた", n)
    res = copy_items([os.path.join(A, "F")], B)
    assert r(os.path.join(B, "F", "sub", "a.txt")) == "a"
    if made:
        print("junction loop: count=%d, copy finished" % n)
    # 数えている途中の知らせ（件数, 0）と、そこでのキャンセル
    for i in range(300):
        w(os.path.join(A, "Many", "f%03d.txt" % i))

    class Stop(Exception):
        pass
    calls = []

    def cb(i, n):
        calls.append((i, n))
        if n == 0:
            raise Stop()
    import core.file_operations as fo
    fo._CountTick.INTERVAL = 0.0       # 数えている途中の知らせを必ず出させる
    try:
        copy_items([os.path.join(A, "Many")], B, progress_cb=cb)
        raise AssertionError("数えている途中で止められない")
    except Stop:
        pass
    finally:
        fo._CountTick.INTERVAL = 0.2
    assert calls and calls[0][1] == 0, calls[:3]
    assert not os.path.exists(os.path.join(B, "Many")), "キャンセル後に写している"
    # 自分の中へのコピーは始める前に断る
    for dst in (os.path.join(A, "F"), os.path.join(A, "F", "sub")):
        try:
            copy_items([os.path.join(A, "F")], dst)
            raise AssertionError("自分の中へのコピーが走った: " + dst)
        except FileOperationError:
            pass
    print("loop guard / counting progress / self-into copy refused: OK")


class _FakeDlg:
    choice_value = CONFLICT_OVERWRITE
    calls = []

    def __init__(self, src, dst, remaining=0, parent=None, copy=False, verb=None):
        _FakeDlg.calls.append((src, dst, copy))

    def exec_(self):
        return 1
    exec = exec_

    def choice(self):
        return _FakeDlg.choice_value

    def apply_to_all(self):
        return False


def _wait_ops(fn, timeout=6.0):
    import time
    t = time.time()
    while time.time() - t < timeout:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.02)
    return False


def test_ui_paths(done):
    import ui.conflict_dialog as cd
    orig = cd.ConflictDialog
    cd.ConflictDialog = _FakeDlg
    try:
        for verb_move in (False, True):
            for choice, expect in ((CONFLICT_OVERWRITE, "new"), (CONFLICT_SKIP, "old")):
                # D&D
                A, B = fresh("ui_dd_%d_%s" % (verb_move, choice))
                w(os.path.join(A, "a.ma"), "new"); w(os.path.join(B, "a.ma"), "old")
                _FakeDlg.choice_value = choice; _FakeDlg.calls = []
                b._on_files_dropped([os.path.join(A, "a.ma")], B,
                                    "move" if verb_move else "copy")
                ok = _wait_ops(lambda: r(os.path.join(B, "a.ma")) == expect
                               and sorted(os.listdir(B)) == ["a.ma"])
                assert _FakeDlg.calls, "D&D で衝突ダイアログが出ていない"
                assert _FakeDlg.calls[0][2] == (not verb_move), _FakeDlg.calls
                assert ok, ("D&D", verb_move, choice, os.listdir(B), r(os.path.join(B, "a.ma")))
                # 貼り付け
                A, B = fresh("ui_pv_%d_%s" % (verb_move, choice))
                w(os.path.join(A, "a.ma"), "new"); w(os.path.join(B, "a.ma"), "old")
                _FakeDlg.calls = []
                b._transfer_with_progress([os.path.join(A, "a.ma")], B, verb_move,
                                          "移動" if verb_move else "コピー")
                ok = _wait_ops(lambda: r(os.path.join(B, "a.ma")) == expect
                               and sorted(os.listdir(B)) == ["a.ma"])
                assert _FakeDlg.calls, "貼り付けで衝突ダイアログが出ていない"
                assert ok, ("paste", verb_move, choice, os.listdir(B))
        # 同じフォルダへの貼り付け（コピー）はダイアログを出さず連番
        A, _ = fresh("ui_self")
        w(os.path.join(A, "a.ma"), "me")
        _FakeDlg.calls = []
        b._transfer_with_progress([os.path.join(A, "a.ma")], A, False, "コピー")
        ok = _wait_ops(lambda: len(os.listdir(A)) == 2)
        assert not _FakeDlg.calls and ok and r(os.path.join(A, "a.ma")) == "me", os.listdir(A)
        print("UI D&D / paste follow the chosen button: OK")
    finally:
        cd.ConflictDialog = orig
    done()


def main():
    test_copy_core()
    test_self_copy_and_move()
    test_folder_merge_copy()
    test_overwrite_undo_restores()
    test_loops_and_counting()

    def end():
        finish(True)
    QTimer.singleShot(50, lambda: test_ui_paths(end))


run(main, timeout=90000)
