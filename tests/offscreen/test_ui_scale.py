# -*- coding: utf-8 -*-
"""画面の大きさ（75〜150%）の計算・反映・持ち越し（2026-12-26）。"""
import ast
import glob
import re
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import QTest, ROOT, app, finish, run, sm, tmpdir  # noqa: E402
from core import ui_scale as us  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def wait(cond, ms=8000):
    for _ in range(ms // 50):
        if cond():
            return True
        QTest.qWait(50)
    return cond()


SIZE_CALLS = {"setFixedSize", "setFixedWidth", "setFixedHeight", "setMinimumWidth",
              "setMinimumHeight", "setMinimumSize", "setMaximumWidth", "setMaximumHeight",
              "setContentsMargins", "setSpacing", "setIconSize", "resize"}


def _bare(node):
    """dpx を通していない 2 以上の数がそのまま渡っているか。"""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, int) and not isinstance(node.value, bool) \
            and 1 < abs(node.value) < 10000
    if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "QSize":
        return any(_bare(a) for a in node.args)
    return False


def scan():
    bad = []
    for p in sorted(glob.glob(os.path.join(ROOT, "ui", "*.py"))):
        with open(p, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
                continue
            where = "%s:%d %s" % (os.path.basename(p), n.lineno, n.func.attr)
            if n.func.attr in SIZE_CALLS and any(_bare(a) for a in n.args):
                bad.append(where)
            if n.func.attr == "setStyleSheet" and n.args:
                a = n.args[0]
                ok = (isinstance(a, ast.Constant) and not a.value) or \
                    (isinstance(a, ast.Call) and getattr(a.func, "id", "") in ("dcss", "build_qss"))
                # 計算済みの px を差し込むだけの物（文の側に数字の px が無い）
                ok = ok or (isinstance(a, ast.BinOp) and isinstance(a.left, ast.Constant)
                            and not re.search(r"\d+px", a.left.value) and "dpx" in ast.dump(a.right))
                if not ok:
                    bad.append(where)
    return bad


def step():
    # 計算: OS の拡大は Qt が掛ける。Maya の中は Maya の倍率 ÷ Qt の倍率
    for v, w in ((100, 100), (150, 150), ("125", 125), (None, 100), (90, 85), ("x", 100)):
        check(us.normalize(v) == w, "normalize(%r) → %s" % (v, w))
    us.set_percent(150)
    check(us.dpx(20) == 30 and us.dpx(1) == 1 and us.dpx(0) == 0, "dpx: 1px の線は太らない")
    check(us.undpx(us.dpx(300)) == 300, "undpx は dpx の逆")
    css = us.dcss("a{border:1px solid;padding:2px 10px;image:url(x_12px.png);}")
    check("1px solid" in css and "3px 15px" in css and "x_12px.png" in css, "dcss %s" % css)
    us.set_percent(100)
    check(us.dcss("a{padding:7px;}") == "a{padding:7px;}", "100% では変えない")
    bad = scan()
    check(not bad, "寸法の直書きなし %r" % bad[:12])

    root = tmpdir("mfm_scale_")
    for n in ("a.ma", "b.ma", "c.txt"):
        open(os.path.join(root, n), "w").close()
    sm.set("column_icon_size_list", 20, save=False)
    w = MainWindow(settings_manager=sm)
    w.resize(1000, 480)
    w.show()
    QTest.qWait(300)
    b = w._areas[0].browser
    b.navigate_to(root)
    pick = [os.path.join(root, n) for n in ("a.ma", "b.ma")]
    check(wait(lambda: all(b._column_view._proxy_index_for_path(p).isValid() for p in pick)), "一覧が出る")
    b._proxy.set_column_filter(root, ".ma")
    b.select_paths_when_visible(pick)
    norm = lambda ps: sorted(os.path.normcase(os.path.normpath(p)) for p in ps)
    sel = lambda br: norm(br._column_view._drop_ancestor_dirs(br._get_selected_paths()))
    QTest.qWait(2900)          # 移動直後の自己修復（最長 2.6 秒後）が終わるまで
    check(wait(lambda: sel(b) == norm(pick)), "2 件を選んだ")
    w._open_settings()
    d = w._settings_dlg
    check([d._scale_combo.itemData(i) for i in range(d._scale_combo.count())] == [75, 85, 100, 115, 125, 150],
          "選択肢")
    head = b._column_view._COL_HEADER_H
    size0 = (w.width(), w.height())
    from ui import main_window as mw
    made = []
    keep = mw.MainWindow.show
    mw.MainWindow.show = lambda s: (made.append(s), keep(s))[1]
    try:
        d._scale_combo.setCurrentIndex(d._scale_combo.findData(125))
        d._scale_combo.activated.emit(d._scale_combo.currentIndex())
        check(wait(lambda: bool(made)), "窓が作り直された")
    finally:
        mw.MainWindow.show = keep
    if not made:
        finish(False)
        return
    n = made[-1]
    nb = n._areas[0].browser
    check(sm.get("ui_scale_percent") == 125 and us.percent() == 125, "保存と反映")
    check(nb._column_view._COL_HEADER_H == int(round(head * 1.25)), "見出しの高さも変わる")
    scr = app.primaryScreen().availableGeometry()
    check(n.height() == min(int(size0[1] * 1.25), scr.height()), "窓も広がる %d→%d" % (size0[1], n.height()))
    check(n.width() >= size0[0], "画面より大きい窓を縮めない %d→%d" % (size0[0], n.width()))
    check(wait(lambda: sel(nb) == norm(pick)), "選択が残る %r" % sel(nb))
    check(norm([nb.current_path()]) == norm([root]) or wait(
        lambda: norm([nb.current_path()]) == norm([root]), 1000), "場所が残る %s" % nb.current_path())
    check(".ma" in str(nb._proxy._col_filters), "フィルタが残る")
    check(sm.get("column_icon_size_list") == 20, "自分で選んだ表示サイズは変えない")
    check(wait(lambda: n._settings_dlg is not None and n._settings_dlg.isVisible(), 3000), "設定画面が開き直る")
    # 列の幅は 100% の時の値で保存し、大きさを戻しても育たない
    cv = nb._column_view
    cv.setColumnWidths([us.dpx(300)] * 4)
    cv.persist_column_widths()
    check(sm.get("column_widths")[0] == 300, "列幅の保存 %r" % sm.get("column_widths")[:2])
    n.close()
    finish(not fails)


run(step, delay=100, timeout=60000)
