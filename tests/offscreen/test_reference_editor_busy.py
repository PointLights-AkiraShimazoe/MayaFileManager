# -*- coding: utf-8 -*-
"""r161: 大きなシーンの上書き保存で画面を止めない・保存中だと分かる（2026-12-22）。"""
import os, threading, time
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run, QTest, QTimer
from core.compat import QWidget
from core import ma_refs

FAILS = []


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


HEAD = ('//Maya ASCII 2026 scene\nrequires maya "2026";\n'
        'file -rdi 1 -ns "hero" -rfn "heroRN" -op "VERS|2027|CHNG|Mon, Aug 17\n, 2026|" -typ "mayaBinary" "D:/x/Hero.mb";\n'
        'file -rdi 1 -ns "bag" -rfn "bagRN" -typ "mayaBinary" "D:/x/Bag;v2.mb";\n'
        'file -r -ns "hero" -dr 1 -rfn "heroRN" -typ "mayaBinary" "D:/x/Hero.mb";\n'
        'file -r -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/x/Bag;v2.mb";\n')
NODE = ('createNode reference -n "heroRN%d";\n\tsetAttr ".ed" -type "dataReferenceEdits" "heroRN" "" 1 2 '
        '"|hero:root|hero:ctrl" "tx" " 1";\n'
        'createNode animCurveTL -n "c%d";\n\tsetAttr -s 3 ".ktv[0:2]"  1 0 2 3.5 3 9;\n')
TAIL = ('createNode reference -n "bagRN";\n\tsetAttr ".ed" -type "x" "bag:a";\n'
        'connectAttr "bagRN.phl[1]" "c1.i";\nconnectAttr "c1.o" "hero:ctrl.tx";\nselect -ne :time1;\n\tsetAttr ".o" 1;\n')


class Host(QWidget):
    def _ask_readonly_then(self, path, proceed, note="", **k):
        proceed()

    def _run_bg(self, work, done):
        box = []
        threading.Thread(target=lambda: box.append(work()), daemon=True).start()
        t = QTimer(self)
        t.timeout.connect(lambda: (t.stop(), done(box[0])) if box else None)
        t.start(10)


def edited(path):
    ops = [{"node": e["node"], "orig_path": e["path"], "orig_namespace": e["namespace"],
            "orig_loaded": e["loaded"], "path": e["path"], "namespace": e["namespace"],
            "loaded": e["loaded"], "delete": False} for e in ma_refs.parse_file(path)]
    ops[0]["namespace"] = "heroB"
    ops[1]["delete"] = True
    return ops


def main():
    import ui.reference_editor as re_mod
    re_mod.QMessageBox.question = staticmethod(lambda *a, **k: re_mod.QMessageBox.Yes)
    crit = []
    re_mod.QMessageBox.critical = staticmethod(lambda *a, **k: crit.append(a[2]))
    d = tmpdir()
    # 1) 分けて処理しても、一度に処理した結果と 1 文字も違わない（改行 2 種 × 区切り各種）
    p = os.path.join(d, "s.ma")
    for nl in ("\n", "\r\n"):
        text = (HEAD + "".join(NODE % (i, i) for i in range(60)) + TAIL).replace("\n", nl)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        ops = edited(p)
        want = ma_refs.apply_to_text(text, ops)
        same = True
        for n in (1, 7, 50, 333, 4096):
            with open(p, encoding="utf-8", newline="") as f, \
                    open(p + ".o", "w", encoding="utf-8", newline="") as g:
                ma_refs._transform(f, g, ops, chunk=n)
            with open(p + ".o", encoding="utf-8", newline="") as f:
                same = same and f.read() == want
        check(same and want != text, "分けて処理しても結果は同じ %r" % nl)
    # 2) 途中で失敗したら元のファイルのまま・一時ファイルが残らない
    keep = ma_refs._transform
    ma_refs._transform = lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full"))
    try:
        ma_refs.apply_to_file(p, ops)
        check(False, "失敗が伝わる")
    except OSError:
        check(open(p, encoding="utf-8", newline="").read() == text
              and not os.path.exists(p + ".mfm_new"), "失敗しても元のファイルのまま")
    ma_refs._transform = keep
    # 他のアプリが開いていても保存できる
    f = open(p, encoding="utf-8")
    try:
        ma_refs.apply_to_file(p, ops)
        check(open(p, encoding="utf-8", newline="").read() == want
              and open(p + ".mfm_bak", encoding="utf-8", newline="").read() == text, "開かれていても保存でき、控えは元の中身")
    finally:
        f.close()
    # 3) 大きなシーン: 保存中も画面が動き、保存中と分かり、操作と閉じるを止める
    big = os.path.join(d, "big.ma")
    block = "".join(NODE % (i, i) for i in range(4000))
    with open(big, "w", encoding="utf-8", newline="") as f:
        f.write(HEAD)
        while f.tell() < 90 * 1024 * 1024:
            f.write(block)
        f.write(TAIL)
    host = Host()
    ed = re_mod.ReferenceEditor(parent=host, ma_file_path=big, run_open=lambda *a: None)
    ed.show()
    app.processEvents()
    ed._ops = edited(big)
    t0 = time.monotonic()
    ed._apply_to_file()
    check(time.monotonic() - t0 < 0.5, "押した後すぐ画面に戻る")
    ov = ed._busy
    check(ov is not None and ov.isVisible() and ov.geometry() == ed.rect(), "エディタを覆う表示が出る")
    gap, last, texts, closed = 0, time.monotonic(), set(), False
    while ed._busy is not None and time.monotonic() - t0 < 80:
        app.processEvents()
        now = time.monotonic()
        gap, last = max(gap, now - last), now
        try:
            texts.add(ov._label.text())
        except RuntimeError:
            pass
        if not closed and now - t0 > 0.2:
            closed = True
            ed.close()
            check(ed.isVisible(), "保存中は閉じない")
            ed.reject()
            check(ed.isVisible(), "保存中は Esc でも閉じない")
            under = ed.childAt(ed._close_btn.mapTo(ed, ed._close_btn.rect().center()))
            check(under is ov, "保存中はボタンを押せない")
        time.sleep(0.005)
    print("最大の停止 %.2f 秒 / 全体 %.1f 秒" % (gap, time.monotonic() - t0))
    check(gap < 0.7, "保存中も画面が止まらない（最大 %.2f 秒）" % gap)
    check(any("%" in t for t in texts), "進み具合が出る %r" % sorted(texts)[:3])
    check(not crit and ed._busy is None and ed._table.rowCount() == 1, "保存が終わり、読み直される %r" % crit)
    check("heroB" in open(big, encoding="utf-8").read(4096), "保存されている")
    ed._discard_ok = True
    ed.close()
    QTest.qWait(50)
    finish(not FAILS)


run(main, delay=300, timeout=120000)
