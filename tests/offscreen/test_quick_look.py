# -*- coding: utf-8 -*-
"""r163: Space でその場でプレビュー（Quick Look）を «ちゃんと» 動かす
（ユーザー指摘 2026-12-13 «スペースキーでプレビューは全くできない»）。

それまでは入れ物の QColumnView にだけイベントフィルタが付いていて、キーを受ける
中のカラムからは一度も開かなかった。実際のキー入力（窓へ送る）で確かめる。

- カラムでファイルを選んで Space → 開く（画像・テキスト・cp932 のテキスト・.ma・フォルダ）
- 開いたまま ↓ で選択を動かすと付いてくる
- もう一度 Space／Esc で閉じる
- フィルタ欄で Space は文字として入り、プレビューは開かない
- 書庫カラムの中のファイルも Space でプレビュー（テンポラリへ展開した実体）
- 窓はフォーカスを奪わない（開いた後も選択のビューにフォーカス）
"""
import os, zipfile
from _common import *  # noqa: F401,F403
from _common import app, make_panel, find_item_wait as find_item, tmpdir, finish, run, Qt, QTest
from core.compat import QImage, QColor, QLineEdit
from PySide6.QtCore import QItemSelectionModel

fails = []
def check(c, m):
    print(("OK   " if c else "FAIL ") + m, flush=True)
    if not c: fails.append(m)

root = tmpdir()
img = QImage(640, 360, QImage.Format_RGB32); img.fill(QColor("#336699")); img.save(os.path.join(root, "a_board.png"))
open(os.path.join(root, "b_notes.txt"), "w", encoding="utf-8").write("hello\nquick look\n")
open(os.path.join(root, "c_sjis.txt"), "wb").write("日本語のメモ\n".encode("cp932"))
open(os.path.join(root, "d_scene.ma"), "w").write("//Maya ASCII 2025 scene\nrequires maya \"2025\";\n")
os.makedirs(os.path.join(root, "e_folder", "sub"))
open(os.path.join(root, "e_folder", "x.txt"), "w").close()
with zipfile.ZipFile(os.path.join(root, "f_pack.zip"), "w") as z:
    z.writestr("inner/readme.txt", "inside the zip")

b = make_panel(1300, 700)
b.navigate_to(root)

def settle(ms=300):
    QTest.qWait(ms); app.processEvents()

def key(k, w=None):
    win = b.window().windowHandle()
    QTest.keyClick(win, k)
    settle(200)

def ql():
    return b._quick_look

def s1():
    b.window().activateWindow(); settle()
    cv, rect, idx0 = find_item(b, "a_board.png")
    check(cv is not None, "項目が見つかる")
    for _ in range(30):     # 全体で流すと遅いので、クリックが届いて選ばれるまで待つ
        QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center()); settle()
        if getattr(b, "_ql_last_clicked", "").endswith("a_board.png"):
            break
        cv, rect, idx0 = find_item(b, "a_board.png")
    cv.setFocus(); settle()
    if not cv.currentIndex().isValid():
        # 待つ間に一覧が並び替わるので、位置は使う直前に取り直す（古い物を渡すと落ちる）
        cv, rect, idx0 = find_item(b, "a_board.png")
        cv.selectionModel().setCurrentIndex(idx0, QItemSelectionModel.NoUpdate)
    from core.compat import QApplication as _QA
    key(Qt.Key_Space)
    check(ql() is not None and ql().isVisible(), "カラムで Space → 開く")
    check(ql() is not None and ql().current_path().endswith("a_board.png") and ql()._stack.currentIndex() == 0,
          "画像として表示（%s / %s）" % (ql().current_path() if ql() else "", ql()._stack.currentIndex() if ql() else ""))
    from core.compat import QApplication
    fw = QApplication.focusWidget()
    check(fw is not None and fw is not ql() and not ql().isAncestorOf(fw), "フォーカスを奪わない（%r）" % fw)
    key(Qt.Key_Down)
    check(ql().current_path().endswith("b_notes.txt") and "quick look" in ql()._text_view.toPlainText(),
          "↓ で付いてくる（テキスト）")
    key(Qt.Key_Down)
    check("日本語のメモ" in ql()._text_view.toPlainText(), "cp932 のテキストも読める")
    key(Qt.Key_Down)
    check("Maya" in ql()._meta_label.text() and "requires" in ql()._text_view.toPlainText(), ".ma は版と先頭")
    b._ql_timer.stop(); ql().show_for(os.path.join(root, "e_folder")); settle()   # フォルダは並びの先頭なので直接
    check("x.txt" in ql()._text_view.toPlainText() and "sub" in ql()._text_view.toPlainText(), "フォルダは中身の一覧")
    # ← → で兄弟を順に（見られない物・フォルダは飛ばす）。本体の選択で戻されない
    ql().show_for(os.path.join(root, "a_board.png")); settle()
    ql().step(1); settle(450)
    check(ql().current_path().endswith("b_notes.txt"), "→ で次のファイル")
    ql().step(1); ql().step(1); settle(450)
    check(ql().current_path().endswith("d_scene.ma"), "見られる物だけ順に")
    ql().step(1); settle(450)
    check(ql().current_path().endswith("f_pack.zip") and "readme.txt" in ql()._text_view.toPlainText(),
          "フォルダは飛ばし、書庫は中身の一覧（%s）" % ql()._text_view.toPlainText()[:60])
    ql().step(1); settle(450)
    check(ql().current_path().endswith("a_board.png"), "最後の次は先頭へ回る")
    ql().step(-1); settle(450)
    check(ql().current_path().endswith("f_pack.zip"), "先頭の前は最後へ回る")
    ql().step(-1); ql().step(-1); settle(450)
    check(ql().current_path().endswith("c_sjis.txt"), "← で前のファイル（本体の選択で戻されない）")
    # 開いたまま本体で別のファイルをクリック → すぐ変わり、古い選択で戻らない
    cv2, r2, _ = find_item(b, "b_notes.txt")
    QTest.mouseClick(cv2.viewport(), Qt.LeftButton, Qt.NoModifier, r2.center()); settle(500)
    check(ql().current_path().endswith("b_notes.txt"), "本体のクリックで変わり、そのまま（%s）" % ql().current_path())
    key(Qt.Key_Space)
    check(not ql().isVisible(), "もう一度 Space で閉じる")
    key(Qt.Key_Space)
    check(ql().isVisible(), "また開く")
    key(Qt.Key_Escape)
    check(not ql().isVisible(), "Esc で閉じる")
    # 親のカラム（フォルダが «現在の項目»）にフォーカスが残っていても、クリックしたファイルが出る
    cv3, r3, _ = find_item(b, "c_sjis.txt")
    QTest.mouseClick(cv3.viewport(), Qt.LeftButton, Qt.NoModifier, r3.center()); settle(400)
    from core.compat import QListView as _QLV
    parents = [v for v in b._column_view.findChildren(_QLV) if v.isVisible() and v is not cv3
               and v.currentIndex().isValid() and b._resolve_path(v.currentIndex()) and
               os.path.normcase(os.path.normpath(b._resolve_path(v.currentIndex()))) == os.path.normcase(os.path.normpath(root))]
    if parents:
        parents[0].setFocus(); settle()
    key(Qt.Key_Space)
    check(ql().isVisible() and ql().current_path().endswith("c_sjis.txt") and "日本語のメモ" in ql()._text_view.toPlainText(),
          "親のカラムにフォーカスがあっても、一発でクリックしたファイルの中身（%s / 親カラム %d）" % (ql().current_path(), len(parents)))
    key(Qt.Key_Escape)
    # フィルタ欄では Space は文字
    edits = [e for e in b.findChildren(QLineEdit) if e.isVisible() and not e.isReadOnly()
             and e is not getattr(b._addr_bar, "_edit", None)]
    if edits:
        e = edits[-1]; e.setFocus(); settle(); e.clear()
        QTest.keyClicks(e, "a b"); settle()
        check(e.text() == "a b" and not ql().isVisible(), "入力欄の Space は文字として入る")
        e.clear(); settle()
    # 書庫カラムの中
    cv, rect, _ = find_item(b, "f_pack.zip")
    QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center()); settle(600)
    ac = b._archive_col
    check(ac.isVisible(), "書庫カラムが開く")
    ac._view.setFocus(); settle()
    key(Qt.Key_Space)
    check(ql().isVisible() and ql().current_path().endswith("f_pack.zip") and "readme.txt" in ql()._text_view.toPlainText(),
          "書庫を選んだ直後（書庫カラムにフォーカス）でも Space で中身の一覧")
    key(Qt.Key_Escape)
    m = ac._view.model()
    inner = None
    for i in range(m.rowCount()):
        it = m.item(i)
        if it.text() == "inner":
            ac._view.setCurrentIndex(it.index()); settle()
            inner = it.child(0)
    if inner is not None:
        ac._view.setCurrentIndex(inner.index())
        ac._view.selectionModel().select(inner.index(), QItemSelectionModel.ClearAndSelect)
        settle()
        for v in ac._view.findChildren(type(cv)):
            if v.isVisible() and v.model() is m and v.rootIndex() == inner.index().parent():
                v.setFocus()
        settle()
        key(Qt.Key_Space)
        check(ql().isVisible() and "inside the zip" in ql()._text_view.toPlainText()
              and "f_pack.zip" in ql()._title_label.text(), "書庫の中のファイルもプレビュー（%s）" % ql()._title_label.text())
    else:
        check(False, "書庫の中身が出ない")
    finish(not fails)

run(s1, delay=900)
