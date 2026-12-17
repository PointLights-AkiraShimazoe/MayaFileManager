# -*- coding: utf-8 -*-
"""2026-12-17（ユーザー指示）: 最下部に、最後にクリックしたエリアの選択の情報を出す。

* 1 件のファイル: サイズ・更新日時・更新者（Perforce なら最後の登録者、他は所有者）
* 1 件のフォルダ: 配下のファイル数・フォルダ数・合計・最新
* 複数: 選択数・合計・平均"""
import os
import time
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run
from core import selection_info as si

d = tmpdir()
sub = os.path.join(d, "sub")
os.makedirs(os.path.join(sub, "deep"))
with open(os.path.join(d, "a.ma"), "w") as f:
    f.write("//Maya ASCII 2027 scene\nrequires maya \"2027\";\n" + "x" * 1000)
with open(os.path.join(d, "b.txt"), "w") as f:
    f.write("y" * 3000)
with open(os.path.join(sub, "c.bin"), "wb") as f:
    f.write(b"z" * 2048)
with open(os.path.join(sub, "deep", "d.bin"), "wb") as f:
    f.write(b"z" * 1024)


def step():
    a = si.summarize([os.path.join(d, "a.ma")], p4_user=lambda p: ("kenji", 1700000000))
    t, tip = si.format_line(a)
    assert a["kind"] == "file" and "KB" in t and "kenji" in t and "Maya 2027" in t, t
    assert "Perforce" in tip or "kenji" in tip, tip
    b = si.summarize([sub])
    t, _ = si.format_line(b)
    assert b["files"] == 2 and b["dirs"] == 1 and b["total"] == 3072, b
    assert "3.0 KB" in t, t
    m = si.summarize([os.path.join(d, "a.ma"), os.path.join(d, "b.txt"), sub])
    t, _ = si.format_line(m)
    assert m["count"] == 3 and m["files"] == 2 and m["dirs"] == 1, m
    assert ("平均" in t or "Average" in t) and ("合計" in t or "Total" in t), t
    print("summaries: OK")

    from core.settings_manager import SettingsManager
    from ui.main_window import MainWindow
    w = MainWindow(settings_manager=SettingsManager())
    w.resize(1200, 600)
    w.show()
    b0 = w._areas[0].browser
    b0.navigate_to(d)
    for _ in range(60):
        app.processEvents()
        time.sleep(0.03)
    w._selection_for_info = lambda: (b0, [os.path.join(d, "b.txt")])
    w._poll_selection_info()
    for _ in range(100):
        app.processEvents()
        time.sleep(0.02)
        if w._sel_info_label.text() not in ("", "…"):
            break
    assert "KB" in w._sel_info_label.text(), w._sel_info_label.text()
    # 一時メッセージが出ても隠れない（常設欄）・幅がある
    w.statusBar().showMessage("temporary message")
    for _ in range(10):
        app.processEvents(); time.sleep(0.02)
    lab = w._sel_info_label
    assert lab.isVisible() and lab.width() > 50, (lab.isVisible(), lab.width())
    print("status bar shows the selection: OK", w._sel_info_label.text())
    finish(True)


run(step, delay=500)
