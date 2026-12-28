# -*- coding: utf-8 -*-
"""上の帯が、狭い窓・75〜150%・日英のどれでも切れず、重ならず、そろっていること（2026-12-27・28）。

以前は、部品の寸法だけを倍率に合わせ、見た目の定義（QSS）は 100% のまま測っていた。まとまり同士しか
比べず、中の部品の重なりと段の間も見ていなかったので、実際の窓の詰まりに気付けなかった。

幅は実際の文字幅で測る。色は全ツール共通の決まり（注意・更新 = status_busy）と同じ役割から取る。
"""
import os
import sys

# 書体が無いと代わりの四角の幅で測ってしまう
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts"))
from _common import finish, run, sm
from core import i18n, standby as sb, ui_scale
from core.compat import QPoint, QRect, QToolButton
from test_standby_chip import Fake, LOAD, st
from core.compat import QtCore

fails = []
STATES = {"普段": st("ready", load=LOAD), "長引き": st("preparing", elapsed=75.0, load=dict(LOAD, ws_mb=13312, cpu_percent=100.0)),
          "窓で停止": st("failed", "failed", blocked=["x"]), "失敗": st("failed", "failed"),
          "やり直し待ち": st("paused", "backoff"), "休止": st("paused", "low_memory")}


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def wait(ms):
    lp = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, lp.quit)
    (lp.exec if hasattr(lp, "exec") else lp.exec_)()


def rect(w, root):
    return QRect(w.mapTo(root, QPoint(0, 0)), w.size())


def text_fits(b):
    """文字と絵が、ボタンの中に全部入っているか。"""
    need = b.fontMetrics().horizontalAdvance(b.text())
    if not b.icon().isNull():
        need += b.iconSize().width()
    return b.width() >= need and b.height() >= b.fontMetrics().height()


def layout(w, dp):
    """段の間・左右の端・行の中心・部品どうしの重なりを測る。問題のある所だけ返す。"""
    hd, d, a, p, ld = w._header_widget, w._dcc_hdr, w._action_blk, w._prefs_blk, w._lead_blk
    R = lambda x: rect(x, hd)
    left = ([ld.top_btn, ld.compact_btn, ld.dir_btn, hd._mb], [p.layout().itemAt(0).widget(), p.lang, p.theme])
    mid = ([d.maya_setup_btn, d.maya_ver, d.maya_badge, d.switch, d.blender_badge, d.blender_ver],
           [d.standby_chip, d.maya_conn, d.refresh_btn, d.launch_btn, d.front_btn, d.blender_conn])
    upd = getattr(a, "update_btn", None)
    right = ([a.preset_btn, a.click_icon, a.click_combo, a.dnd_icon, a.dnd_combo, a.settings_btn],
             [upd, a.cleanup_label, a.cleanup_cb])
    bad, rows = [], []
    for pair in (left, mid, right):
        cs = []
        for r in pair:
            r = [x for x in r if x is not None and x.isVisible()]
            c = [R(x).top() + x.height() / 2.0 for x in r]
            if max(c) - min(c) > 1.5:
                bad.append(("行の中心がずれる", c))
            g = sorted(((R(x).left(), R(x).left() + x.width()) for x in r))
            if any(q[0] - z[1] < dp(4) for z, q in zip(g, g[1:])):
                bad.append(("隣と近い", g))
            cs.append((sum(c) / len(c), min(R(x).top() for x in r), max(R(x).top() + x.height() for x in r)))
        if cs[1][1] - cs[0][2] < dp(6) - 1:
            bad.append(("段の間", cs[1][1] - cs[0][2]))
        rows.append(cs)
    # 同じ高さに並んだまとまりは、行の中心もそろう
    for i, x in enumerate(rows):
        for y in rows[i + 1:]:
            if abs(x[0][0] - y[0][0]) < dp(30) and max(abs(x[k][0] - y[k][0]) for k in (0, 1)) > 1.5:
                bad.append(("まとまりの間で行がずれる", x, y))
    ends = {"左端": (R(ld.top_btn).left(), R(p).left()), "右端": (R(a.settings_btn).right(), R(a.cleanup_cb).right()),
            "Maya の欄の左": (R(d.maya_ver).left(), R(d.maya_conn).left()), "Maya の欄の右": (R(d.maya_ver).right(), R(d.maya_conn).right()),
            "Blender の欄の左": (R(d.blender_ver).left(), R(d.blender_conn).left()),
            "Blender の欄の右": (R(d.blender_ver).right(), R(d.blender_conn).right())}
    bad += [(k, v) for k, v in ends.items() if abs(v[0] - v[1]) > 1]
    if R(ld.top_btn).left() < dp(10) - 1 or hd.width() - 1 - R(a.settings_btn).right() < dp(10) - 1 or R(ld.top_btn).top() < dp(6) - 1:
        bad.append(("帯の余白", R(ld.top_btn).getRect(), R(a.settings_btn).getRect()))
    every = [x for g in (left, mid, right) for r in g for x in r if x is not None and x.isVisible()]
    bad += [("重なり", x.objectName(), y.objectName(), R(x).getRect(), R(y).getRect())
            for i, x in enumerate(every) for y in every[i + 1:] if R(x).intersects(R(y))]
    bad += [("はみ出し", x.objectName(), R(x).getRect()) for x in every if not hd.rect().contains(R(x))]
    return bad


def ink_ends(w):
    """歯車とスイッチの、画面に見えている右端（帯の右端からの画素）。部品の枠ではなく、描かれた絵で測る。"""
    hd, a = w._header_widget, w._action_blk
    img, out = hd.grab().toImage(), []
    r = img.width() / float(hd.width())
    for x in (a.settings_btn, a.cleanup_cb):
        q = rect(x, hd)
        ys = range(int((q.top() + 2) * r), int((q.bottom() - 1) * r))
        bg = img.pixelColor(img.width() - 2, ys[0])
        far = lambda c: abs(c.red() - bg.red()) + abs(c.green() - bg.green()) + abs(c.blue() - bg.blue()) > 90
        out.append(next(i for i in range(img.width()) if any(far(img.pixelColor(img.width() - 1 - i, y)) for y in ys)))
    return out


def spots(w):
    hd, d = w._header_widget, w._dcc_hdr
    return [rect(x, hd).getRect() for x in (d.launch_btn, d.maya_ver, d.maya_conn, d.refresh_btn, d.front_btn, d.blender_conn)] + [hd.height()]


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    from pathlib import Path
    from core import maya_version as mv
    from core.compat import QtWidgets
    from core.theme_engine import apply_theme, qss_vars
    from ui.main_window import MainWindow
    from ui.update_ui import UpdateController
    fake = Fake()
    sb.host = lambda make=True: fake
    sb.bridge_problem = lambda *a, **k: ""
    v = qss_vars()
    check((v["status_ok"], v["status_busy"], v["status_alert"]) == ("#59b086", "#c79c4c", "#cc7259"),
          "成功・注意・エラーの色が共通の決まりと同じ")
    for pct in (75, 85, 100, 115, 125, 150):
        sm.set(ui_scale.KEY, pct)
        ui_scale.set_percent(pct)
        apply_theme(QtWidgets.QApplication.instance(), "dark")      # 欄の高さと文字も倍率に合わせる（main.py と同じ順）
        for lang in ("ja", "en"):
            i18n.set_language(lang)
            w = MainWindow(sm)
            w._maybe_offer_maya_bridge = lambda: None
            w._maya_inst = mv.MayaInstallation(2024, Path("C:/x/2024/bin/maya.exe"))
            w.show()
            sm.set(sb.KEY, True)
            w._standby.sync()
            hd, chip, blk = w._header_widget, w._dcc_hdr.standby_chip, w._action_blk
            up = UpdateController(w, blk, relayout=hd._relayout)
            bad = []
            for on in (False, True):
                up._info = {"tag": "v9.9.9", "page": ""}
                up._show(on)
                for width in (720, 960, 1240, 1600):
                    sm.set(sb.KEY, False)
                    w._standby.sync()
                    w.resize(ui_scale.dpx(width), ui_scale.dpx(700))
                    wait(20)
                    off = spots(w)
                    near = rect(w._dcc_hdr.maya_conn, hd).left() - rect(chip, hd).right() - 1
                    if not chip.isVisible() or not text_fits(chip) or chip.icon().isNull() \
                            or not ui_scale.dpx(5) - 1 <= near <= ui_scale.dpx(6) + 1 or not hd.rect().contains(rect(chip, hd)):
                        bad.append((width, "オンにするボタン", chip.isVisible(), chip.width(), near))
                    bad += [(width, "オフ") + x for x in layout(w, ui_scale.dpx)]
                    for ticked in (True, False):
                        blk.cleanup_cb.setChecked(ticked)
                        ends = ink_ends(w)
                        if abs(ends[0] - ends[1]) > 1:
                            bad.append((width, "歯車とスイッチの見えている右端", ticked, ends))
                    sm.set(sb.KEY, True)
                    w._standby.sync()
                    wait(20)
                    for name, s in STATES.items():
                        fake.s = s
                        w._standby.refresh()
                        wait(5)
                        where = (width, name, "Update" if on else "")
                        if not text_fits(chip) or not chip.isVisible() or chip.icon().isNull():
                            bad.append(where + ("印", chip.width(), chip.sizeHint().width()))
                        if "\n" not in chip.toolTip() or (s.get("load") and "CPU" not in chip.toolTip()):
                            bad.append(where + ("説明に負荷が無い", chip.toolTip()))
                        near = rect(w._dcc_hdr.maya_conn, hd).left() - rect(chip, hd).right() - 1
                        if not ui_scale.dpx(5) - 1 <= near <= ui_scale.dpx(6) + 1:
                            bad.append(where + ("Maya の欄の左隣でない", near))
                        if width == 1600 and not chip.text():
                            bad.append(where + ("広いのに省いている", chip.text()))
                        if spots(w) != off:
                            bad.append(where + ("オン/オフで動く", off, spots(w)))
                        bad += [where + x for x in layout(w, ui_scale.dpx)]
                    parts = [hd._lead, hd._mb, hd._prefs, hd._dcc, hd._act]
                    if any(a.geometry().intersects(b.geometry()) for i, a in enumerate(parts) for b in parts[i + 1:]) \
                            or any(not hd.rect().contains(p.geometry()) for p in parts):
                        bad.append((width, on, "帯の重なり・はみ出し", hd.width(), [p.geometry().getRect() for p in parts]))
                    if on and (not up.btn.isVisible() or up.btn.text() != "Update" or not text_fits(up.btn)
                               or not hd.rect().contains(rect(up.btn, hd))
                               or any(rect(up.btn, hd).intersects(rect(b, hd)) for b in
                                      blk.findChildren(QToolButton) + [blk.click_combo, blk.dnd_combo, blk.cleanup_label]
                                      if b is not up.btn and b.isVisible())
                               or not 0 <= rect(blk.cleanup_label, hd).left() - rect(up.btn, hd).right() < ui_scale.dpx(16)):
                        bad.append((width, "Update ボタン", up.btn.geometry().getRect()))
            check(not bad, "%d%% %s: 印と Update が切れない・重ならない %r" % (pct, lang, bad[:4]))
            if len(sys.argv) > 1 and pct in (100, 150):
                w.resize(ui_scale.dpx(720), ui_scale.dpx(700))
                fake.s = STATES["窓で停止" if lang == "en" else "長引き"]
                w._standby.refresh()
                wait(50)
                hd.grab().save("%s_%d_%s.png" % (sys.argv[1], pct, lang))
            sm.set(sb.KEY, False)
            w._standby.sync()
            if len(sys.argv) > 1 and pct in (100, 150):
                wait(50)
                hd.grab().save("%s_%d_%s_off.png" % (sys.argv[1], pct, lang))
            w.close()
            w.deleteLater()


if __name__ == "__main__":
    run(step, timeout=150000)
