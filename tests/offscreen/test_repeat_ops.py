# -*- coding: utf-8 -*-
"""同じ操作を、一覧をクリックし直さずに続けてできる。

新規フォルダ → 名前 → Enter の後、焦点が上の帯のボタンへ移り、次の Ctrl+Shift+N が効かなかった。
削除の後は «何も選んでいない» 状態になり、続けて Delete を押すと入れ物のフォルダを消す確認が出ていた。
"""
import os
from _common import *  # noqa: F401,F403
from _common import app, columns, find_item_wait, finish, make_panel, run, tmpdir, QTest, Qt
from core.compat import QKeySequence, QLineEdit, QListView
import ui.browser_fileops_mixin as fm

fails, asked = [], []
b = make_panel()
top = tmpdir()
sub = os.path.join(top, "sub")
os.makedirs(os.path.join(sub, "in"))
for n in ("a.txt", "b.txt", "c.txt"):
    open(os.path.join(sub, n), "w").close()
b.navigate_to(top)


class Box(fm.QMessageBox):
    @staticmethod
    def warning(_p, _t, msg, *_a):
        asked.append(msg)
        return fm.QMessageBox.Yes


fm.QMessageBox = Box


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def until(fn, ms=4000):
    for _ in range(ms // 50):
        if fn():
            return True
        QTest.qWait(50)
    return bool(fn())


def press(keys):
    """人が押した時と同じ条件（焦点が一覧の中にある時だけ効く）でショートカットを動かす。"""
    b.activateWindow()
    app.processEvents()
    fw = app.focusWidget()
    if fw is None or not (fw is b or b.isAncestorOf(fw)) or not isinstance(fw, (QListView, QLineEdit)):
        return False
    for a in b.actions():
        if a.shortcut() == QKeySequence(keys):
            a.trigger()
            return True
    return False


def editor():
    e = [x for x in b.findChildren(QLineEdit) if x.isVisible() and x.objectName() == "mfmInlineRename"]
    return e[0] if e else None


def click(name):
    cv, rect, _ = find_item_wait(b, name)
    QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
    QTest.qWait(700)


def in_sub():
    fw = app.focusWidget()
    return isinstance(fw, QListView) and os.path.basename(b._resolve_path(fw.rootIndex()) or "") == "sub"


def sel():
    return [os.path.basename(p) for p in b._operation_targets()]


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    click("sub")
    click("a.txt")
    for i in (1, 2, 3):
        ok = press("Ctrl+Shift+N") and until(editor)
        check(ok, "%d 回目の Ctrl+Shift+N で、名前の欄が開く" % i)
        if not ok:
            return
        e = editor()
        e.selectAll()
        QTest.keyClicks(e, "N%d" % i)
        QTest.keyClick(e, Qt.Key_Return)
        check(in_sub(), "Enter の直後、焦点は同じカラム")
    check(all(os.path.isdir(os.path.join(sub, "N%d" % i)) for i in (1, 2, 3)), "3 つとも同じ階層にできる")

    # 名前の欄を開いたまま次を作る（中に入れ子で作らない）
    press("Ctrl+Shift+N")
    until(editor)
    press("Ctrl+Shift+N")
    until(lambda: os.path.isdir(os.path.join(sub, "新しいフォルダ (2)")))
    check(os.path.isdir(os.path.join(sub, "新しいフォルダ (2)")), "編集中に続けて作っても、同じ階層にできる")
    until(editor)
    QTest.keyClick(editor(), Qt.Key_Escape)
    check(in_sub(), "Esc の後も、焦点は同じカラム")

    # 続けて名前変更
    QTest.qWait(300)
    click("a.txt")
    for new in ("a1.txt", "a2.txt"):
        check(press("F2") and until(editor), "続けて F2 で名前を変えられる")
        e = editor()
        e.setText(new)
        QTest.keyClick(e, Qt.Key_Return)
        until(lambda: sel() == [new])

    # 続けて削除: 次の項目が選ばれ、最後まで消しても入れ物のフォルダは対象にならない
    for want in ("a2.txt", "b.txt", "c.txt"):
        check(until(lambda: sel() == [want]), "次に消す物は %s（今 %r）" % (want, sel()))
        check(press("Delete"), "続けて Delete が効く")
        until(lambda: not os.path.exists(os.path.join(sub, want)))
        check(not os.path.exists(os.path.join(sub, want)), "%s が消える" % want)
    QTest.qWait(1200)
    n = 0
    while sel() != ["sub"] and os.listdir(sub) and n < 12:
        have = len(os.listdir(sub))
        press("Delete")
        until(lambda: len(os.listdir(sub)) < have)
        QTest.qWait(400)
        n += 1
    check(not os.listdir(sub), "空になるまで続けて消せる（残り %r）" % os.listdir(sub))
    del asked[:]
    QTest.qWait(1200)
    press("Delete")
    QTest.qWait(300)
    check(not asked and os.path.isdir(sub), "空のカラムで Delete を押しても、入れ物のフォルダを消す確認は出ない")
    check(press("Ctrl+Shift+N") and until(editor) and os.path.isdir(os.path.join(sub, "新しいフォルダ")),
          "空のカラムでも続けて作れる")
    QTest.keyClick(editor(), Qt.Key_Escape)

    # 平坦表示: 作り直しても選択が残り、選んだ物が消えたら同じ行の物が選ばれる
    fd = os.path.join(top, "x_flat")
    os.makedirs(fd)
    for n in "abc":
        open(os.path.join(fd, n + ".txt"), "w").close()
    fc = b._flat_col
    fc.set_sources([fd])
    fc._view.setCurrentIndex(fc._proxy.index(1, 0))
    got = []
    for gone in ("", "b.txt"):
        if gone:
            os.remove(os.path.join(fd, gone))
        fc.refresh()
        got.append([os.path.basename(p) for p in fc.selected_paths()])
    check(got == [["b.txt"], ["c.txt"]], "平坦表示でも続けて選ばれている（%r）" % got)

    # 開いているフォルダを消した後も続けられる
    for n in ("x1", "x2", "x3"):
        os.makedirs(os.path.join(top, n))
    click("x1")
    press("Delete")
    until(lambda: not os.path.exists(os.path.join(top, "x1")))
    check(until(lambda: sel() == ["x2"]), "開いていたフォルダを消すと、次のフォルダが選ばれる（今 %r）" % sel())
    QTest.qWait(1200)
    check(sel() == ["x2"] and press("Delete") and until(lambda: not os.path.exists(os.path.join(top, "x2"))),
          "続けて次のフォルダも消せる（今 %r）" % sel())
    check(os.path.isdir(sub) and os.path.isdir(os.path.join(top, "x3")), "ほかの物は残っている")


run(step, delay=2500, timeout=60000)
