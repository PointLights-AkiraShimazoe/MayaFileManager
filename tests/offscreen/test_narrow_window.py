# -*- coding: utf-8 -*-
"""狭い窓でも、部品が重ならず、アイコンが潰れない（2026-12-26、Maya の中で確認した不具合）。"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import QTest, finish, i18n, run, sm, tmpdir  # noqa: E402
from core import ui_scale  # noqa: E402
from core.compat import QFrame, QListView, Qt, QToolButton  # noqa: E402

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def header(w, tag):
    h = w._header_widget
    parts = [("左端", h._lead), ("メニュー", h._mb), ("言語", h._prefs), ("DCC", h._dcc), ("動作", h._act)]
    bad = [(a, b) for i, (a, x) in enumerate(parts) for b, y in parts[i + 1:]
           if x.geometry().intersects(y.geometry())]
    check(not bad, "%s: 上の帯の部品が重ならない %r" % (tag, bad))
    out = [n for n, x in parts if x.x() < 0 or x.geometry().right() >= h.width()
           or x.geometry().bottom() >= h.height()]
    check(not out, "%s: 上の帯からはみ出さない %r" % (tag, out))
    small = [b.toolTip()[:12] for b in h.findChildren(QToolButton) if b.isVisible() and b.icon()
             and not b.icon().isNull() and b.width() < min(b.iconSize().width(), b.sizeHint().width())]
    check(not small, "%s: アイコンが潰れない %r" % (tag, small))


def all_visible(w, tag):
    """メニューの項目と、エリアの中のアイコンのボタンが全部見える。"""
    h = w._header_widget
    check(h._mb.width() >= h._mb.sizeHint().width(), "%s: メニューの項目が欠けない %d/%d"
          % (tag, h._mb.width(), h._mb.sizeHint().width()))
    a = w._areas[0]
    bar = a.browser._addr_bar
    bs = [bar.copy_btn] + a.browser.findChild(QFrame, "mfmBrowserToolbar").findChildren(QToolButton)
    bad = [b.toolTip()[:12] for b in bs if b.width() < b.iconSize().width()
           or b.mapTo(a, b.rect().topRight()).x() >= a.width()]
    check(not bad, "%s: アドレス欄のボタンが切れない %r" % (tag, bad))


def preset_row(w, tag):
    """プリセットの名前は切れない。入り切らない分は横に流れ、スクロールバーも重ならない。"""
    for a in w._areas[:1]:
        q = a.quick_nav
        sc, bs = q._btn_scroll, q._buttons
        cut = [b.text() for b in bs if b.width() < b.sizeHint().width()]
        check(bs and not cut, "%s: プリセットの名前が切れない %r" % (tag, cut))
        view = sc.viewport()
        low = max(b.mapTo(view, b.rect().bottomLeft()).y() for b in bs)
        check(low < view.height(), "%s: プリセットの下が隠れない %d/%d" % (tag, low, view.height()))
        bar = sc.horizontalScrollBar()
        bar.setValue(bar.maximum())
        last = bs[-1]
        right = last.mapTo(view, last.rect().topRight()).x()
        check(right < view.width(), "%s: 最後のプリセットまで流せる %d/%d" % (tag, right, view.width()))
        bar.setValue(0)
        return bar.maximum()


def small_icon():
    """24px の絵しか無いアイコンでも、大きさを上げた時に小さく残らない。"""
    from core.compat import QIcon, QPixmap, QSize
    from ui.browser_delegates import _grow_icon
    pm = QPixmap(24, 24)
    pm.fill()
    big = _grow_icon(QIcon(pm), 36)
    check(big is not None and big.actualSize(QSize(36, 36)).width() == 36, "小さい絵は拡大する")
    check(_grow_icon(QIcon(pm), 24) is None, "足りている絵はそのまま")


def step():
    small_icon()
    names = ("ダウンロード", "Assets", "Seq", "Tools", "gsMM(p4v)", "gsMM(dev)", "Project_MM_Dev")
    sm._global_state["quick_nav_presets"] = {"default": [
        {"label": n, "path": "C:/", "color": "#2f8f4e" if i < 4 else ""} for i, n in enumerate(names)]}
    from ui.main_window import MainWindow
    root = tmpdir("mfm_narrow_")
    for n in ("a.txt", "b.txt"):
        open(os.path.join(root, n), "w").close()
    for pct in (100, 150):
        sm.set(ui_scale.KEY, pct)
        ui_scale.set_percent(pct)
        for lang in ("ja", "en"):
            i18n.set_language(lang)
            w = MainWindow(settings_manager=sm)
            w.show()
            w._areas[0].browser.navigate_to(root)
            QTest.qWait(400)
            for width in (720, 960, 1100, 1300, 1700):
                w.resize(ui_scale.dpx(width), ui_scale.dpx(700))
                QTest.qWait(60)
                header(w, "%d%% %s 幅%d" % (pct, lang, width))
                all_visible(w, "%d%% %s 幅%d" % (pct, lang, width))
                flow = preset_row(w, "%d%% %s 幅%d" % (pct, lang, width))
                check(width != 720 or flow > 0, "一番狭い幅では横に流れる %d" % flow)
            cv = w._areas[0].browser._column_view
            cols = [v for v in cv.findChildren(QListView) if getattr(v, "_mfm_header", None)]
            check(cols and all(v.iconSize().width() == ui_scale.dpx(cv.column_item_size(v)) for v in cols),
                  "%d%% %s: 一覧のアイコンが大きさに合う %r" % (pct, lang, [v.iconSize().width() for v in cols][:3]))
            hdr = cols[0]._mfm_header
            hdr.resize(ui_scale.dpx(112), hdr.height())
            hdr.layout().activate()
            bs = [b for b in hdr.findChildren(QToolButton) if b.objectName() in ("mfmOrder", "mfmFlat", "mfmView")]
            g = sorted((b.x(), b.x() + b.width()) for b in bs)
            check(len(bs) == 3 and all(b.width() >= ui_scale.dpx(20) - 2 for b in bs)
                  and all(a[1] <= b[0] for a, b in zip(g, g[1:])) and g[-1][1] <= hdr.width(),
                  "%d%% %s: 一番細いカラムでもボタンが潰れない %r" % (pct, lang, g))
            bm = w._areas[0].bookmark_panel
            for bw in (150, 170, 190, 210, 230, 260):
                sp = w._areas[0]._split
                sp.setSizes([ui_scale.dpx(bw), sp.width() - ui_scale.dpx(bw)])
                QTest.qWait(40)
                # 絵だけにした時は絵が、文字も出す時は文字まで入る（この環境の文字は実機より幅が広い）
                cut = [b.text() for b in (bm._sort_btn, bm._apply_sort_btn)
                       if b.width() < (b.iconSize().width() if b.toolButtonStyle() == Qt.ToolButtonIconOnly
                                       else b.sizeHint().width())]
                check(not cut, "%d%% %s: ブックマーク欄 %d のボタンが切れない（幅 %d）%r" % (pct, lang, bw, bm.width(), cut))
            v = cols[-1]
            cv.set_column_item_size(v, 20)
            check(int(sm.get(cv._size_key("list"), 0)) == 20, "保存するのは 100% の時の値")
            cv.set_column_item_size(v, 16)
            w.close()
            w.deleteLater()
            QTest.qWait(50)
    finish(not fails)


run(step, delay=200, timeout=150000)
