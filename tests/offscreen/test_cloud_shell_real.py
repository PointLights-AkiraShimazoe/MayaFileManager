# -*- coding: utf-8 -*-
"""本物の右クリック拡張（Google ドライブ・OneDrive・Dropbox）から項目を読めるか（読むだけ・実行しない）。

全部のテストでは動かさない（エクスプローラーと同じく、入っている右クリック拡張を全部
読み込むため。人の PC の環境に触る）。ツールフォルダに目印のファイル .mfm_real_shell が
ある時だけ動く（git には入らない）。読めた項目と見た目は mfm_diag_cloud.log /
mfm_diag_cloud_*.png に書く。
"""
from _common import *  # noqa: F401,F403
from _common import finish
import os
import time

from core.integrations import cloud_provider as cp
from core.integrations import cloud_shell as cs

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def done_future(value):
    f = cs.Future()
    f.set(value)
    return f


def with_fake(sess, fn):
    orig = cs.open_async
    cs.open_async = lambda service, paths, hwnd=None: done_future(sess)
    os.environ.pop("MFM_NO_SHELL_EXT", None)
    try:
        return fn()
    finally:
        os.environ["MFM_NO_SHELL_EXT"] = "1"
        cs.open_async = orig


from PySide6.QtWidgets import QApplication, QMenu
app = QApplication.instance() or QApplication([])
from ui.browser_context_menu_mixin import ContextMenuMixin as M


class F(object):
    _add_integration_items = M._add_integration_items
    _fill_when_ready = M._fill_when_ready

    def _run_integration_action(self, f, e, l, ps):
        pass                           # 本物は実行しない


_here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.name != "nt" or not os.path.isfile(os.path.join(_here, ".mfm_real_shell")):
    print("SKIP（Windows で目印 .mfm_real_shell がある時だけ）")
    finish(True)
    raise SystemExit(0)

# ── 5) 本物（Windows・各サービスがある時だけ、読むだけ）─────────────
if True:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    prov = cp.CloudProvider()
    try:
        prov.detect()
    except Exception:
        pass
    lines = ["roots=%r" % (prov.roots,)]
    seen = set()
    for svc, root in list(prov.roots):
        if svc in seen:
            continue
        target = None
        try:
            for t in sorted(os.listdir(root)):
                pt = os.path.join(root, t)
                if t.startswith(("$", ".")) or not os.path.isdir(pt):
                    continue
                if svc == "Google Drive":
                    sub = sorted(d for d in os.listdir(pt) if os.path.isdir(os.path.join(pt, d))
                                 and not d.startswith(("$", ".")))
                    if not sub:
                        continue
                    pt = os.path.join(pt, sub[0])
                target = pt
                break
        except OSError:
            continue
        if not target:
            continue
        seen.add(svc)
        t0 = time.perf_counter()
        s = cs.open_for_service(svc, [target], None)
        ms = (time.perf_counter() - t0) * 1000
        lines.append("=== %s %.0fms -> %r" % (svc, ms, s is not None))

        def dump(items, d=0):
            for it in items:
                lines.append("  " * (d + 1) + ("----" if it.separator else
                             "%s%s%s" % (it.text, " [x]" if it.checked else "",
                                         " (絵)" if it.image else "")))
                dump(it.children, d + 1)
        ok = s is not None and any(not i.separator for i in s.items)
        if not ok and svc in cs.GROUP_PICKERS:
            seen_groups = []
            cs.open_group_menu([target], None,
                               lambda g: seen_groups.append([i.text for i in g][:4]) and False)
            lines.append("    まとまり一覧: %r" % (seen_groups,))
        check(ok, "%s: 本物から項目を読める（%.0fms）" % (svc, ms))
        if s is not None:
            dump(s.items)
            cs._current.append(s)
            real = with_fake(s, lambda: cp._shell_actions(svc, [target]))
            # 専用スレッドでも作れる（実際の右クリックはこちら）
            t1 = time.perf_counter()
            fs = cs.open_async(svc, [target])
            ws = fs.wait(10)
            lines.append("    専用スレッド %.0fms -> %r" % ((time.perf_counter() - t1) * 1000,
                                                       [i.text for i in ws.items] if ws else None))
            check(ws is not None and [i.text for i in ws.items] == [i.text for i in s.items],
                  "%s: 専用スレッドでも同じ項目" % svc)
            m2 = QMenu()
            F()._add_integration_items(m2, real, svc, [target])
            m2.adjustSize()
            m2.grab().save(os.path.join(here, "mfm_diag_cloud_%s.png" % svc.replace(" ", "")))
            cs.close_current()
    try:
        with open(os.path.join(here, "mfm_diag_cloud.log"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        pass
    print("\n".join(lines))

finish(not fails)
