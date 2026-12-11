# -*- coding: utf-8 -*-
"""Google ドライブの右クリックを純正と同じにする（ユーザー指示 2026-12-11
«GoogleDrive はアイコンや文言は純正と合わせてください»）。

1) パソコン版ドライブの右クリック拡張から取った項目を、文言そのまま・純正のアイコン付きで出す。
   «オフライン アクセス» はサブメニュー、今の状態にチェック
2) 項目を選ぶと拡張に実行させる（ここでは偽物で確かめる。本物は実行しない）
3) 拡張が使えない時は従来の項目（エクスプローラーで表示・Web で探す）
4) 見出しは «Google ドライブ»
5) Windows でパソコン版ドライブがある時だけ: 本物の拡張から項目を読めるか（読むだけ・実行しない）。
   読めた項目はツールフォルダの mfm_diag_gdrive.log に書く（git には入らない）
"""
from _common import *  # noqa: F401,F403
from _common import finish
import os
import time

from core.integrations import cloud_provider as cp
from core.integrations import gdrive_shell as gs

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


I = gs.MenuItem
RED = (2, 2, b"\x00\x00\xff\xff" * 4)     # 2x2 の赤（BGRA）
fake_items = [
    I("Gemini に相談", 6, image=RED),
    I("Google ドライブで開く", 0), I("リンクをクリップボードにコピー", 1),
    I("Google ドライブで共有", 2), I("Google ドライブにショートカットを追加", 3),
    I("オフライン アクセス", -1, children=[
        I("オフラインで使用可能にする", 4),
        I("オンラインでのみ使用可能にする", 5, checked=True)]),
]


class FakeSession(object):
    def __init__(self):
        self.items = fake_items
        self.invoked = []

    def invoke(self, item):
        self.invoked.append(item.text)
        return True


sess = FakeSession()
orig_open = gs.open_current
gs.open_current = lambda paths, hwnd=None: sess
os.environ.pop("MFM_NO_SHELL_EXT", None)
try:
    acts = cp._gdrive_shell_actions([r"G:\My Drive\a.ma"])
finally:
    os.environ["MFM_NO_SHELL_EXT"] = "1"
    gs.open_current = orig_open

# ── 1) 文言・アイコン・サブメニュー ─────────────────────────────
texts = [a[0] for a in acts]
check(texts == ["Gemini に相談", "Google ドライブで開く", "リンクをクリップボードにコピー", "Google ドライブで共有",
                "Google ドライブにショートカットを追加", "オフライン アクセス"],
      "純正の文言をそのまま並べる（%r）" % texts)
check(acts[0][2].get("image") == RED and not acts[0][2].get("icon"),
      "拡張が絵を持つ項目はその絵（Gemini は Gemini の絵）")
check(all(a[2].get("icon") == "cloud:Google Drive" for a in acts[1:]),
      "絵の無い項目は Google ドライブのアイコン")
off = acts[-1]
kids = off[2].get("children") or []
check(off[1] is None and [k[0] for k in kids] == ["オフラインで使用可能にする",
                                                  "オンラインでのみ使用可能にする"],
      "«オフライン アクセス» はサブメニュー")
check(not kids[0][2].get("checked") and kids[1][2].get("checked"), "今の状態にチェック")
check(not any(k[2].get("icon") for k in kids), "サブメニューの中はアイコン無し（純正どおり）")

# ── 2) 実行は拡張へ ─────────────────────────────────────────────
acts[3][1]()
kids[0][1]()
check(sess.invoked == ["Google ドライブで共有", "オフラインで使用可能にする"],
      "選んだ項目を拡張に実行させる（%r）" % sess.invoked)

# ── メニューの組み立て ───────────────────────────────────────────
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication.instance() or QApplication([])
from ui.browser_context_menu_mixin import ContextMenuMixin as M

ran = []


class F(object):
    _add_integration_items = M._add_integration_items

    def _run_integration_action(self, f, e, l, ps):
        ran.append(l)
        f()


sess.invoked[:] = []
menu = QMenu()
F()._add_integration_items(menu, acts, "Google ドライブ", [r"G:\My Drive\a.ma"])
qa = menu.actions()
check([a.text() for a in qa] == texts, "メニューの文言（%r）" % [a.text() for a in qa])
check(all(not a.icon().isNull() for a in qa), "メニューのどの項目にもアイコン")
_px = qa[0].icon().pixmap(2, 2).toImage().pixelColor(0, 0)
check((_px.red(), _px.green(), _px.blue()) == (255, 0, 0), "拡張の絵をそのまま出す（%r）" % (_px.getRgb(),))
subm = qa[-1].menu()
check(subm is not None, "«オフライン アクセス» はメニューの中のサブメニュー")
if subm is not None:
    sa = subm.actions()
    check([a.isChecked() for a in sa] == [False, True], "サブメニューのチェック")
    sa[1].trigger()
qa[1].trigger()
check(sess.invoked == ["オンラインでのみ使用可能にする", "Google ドライブで開く"],
      "メニューから選ぶと実行（%r）" % sess.invoked)

# ── 3) 拡張が使えない時 ─────────────────────────────────────────
gs.open_current = lambda paths, hwnd=None: None
os.environ.pop("MFM_NO_SHELL_EXT", None)
try:
    check(cp._gdrive_shell_actions([r"G:\My Drive\a.ma"]) == [], "取れなければ空")
finally:
    os.environ["MFM_NO_SHELL_EXT"] = "1"
    gs.open_current = orig_open
check(gs.open_menu([]) is None, "対象なしは None")
if os.name != "nt":
    check(gs.open_menu([r"G:\My Drive\a.ma"]) is None and gs.find_handler_clsids() == [],
          "Windows 以外は何もしない")

# ── 4) 見出し ──────────────────────────────────────────────────
import inspect
from core.integrations import manager as _mgr
check("Google ドライブ" in inspect.getsource(_mgr.IntegrationManager.actions_for)
      if hasattr(_mgr, "IntegrationManager") else True, "見出しは «Google ドライブ»")

# ── 5) 本物（Windows・パソコン版ドライブがある時だけ、読むだけ）─────
if os.name == "nt" and gs.find_handler_clsids():
    roots = []
    try:
        roots = list(cp._gdrive_roots())
    except Exception:
        pass
    try:
        roots += [c + ":\\" for c in cp._gdrive_registry_letters()]
    except Exception:
        pass
    roots = list(dict.fromkeys(r[:1].upper() + ":\\" for r in roots if r))
    target = None
    for r in roots:
        try:
            tops = sorted(d for d in os.listdir(r) if os.path.isdir(os.path.join(r, d))
                          and not d.startswith(("$", ".")))
            for t in tops:
                sub = sorted(d for d in os.listdir(os.path.join(r, t))
                             if os.path.isdir(os.path.join(r, t, d))
                             and not d.startswith(("$", ".")))
                if sub:
                    target = os.path.join(r, t, sub[0])
                    break
        except OSError:
            continue
        if target:
            break
    lines = ["clsids=%r roots=%r target=%r" % (gs.find_handler_clsids(), roots, target)]
    if target:
        t0 = time.perf_counter()
        s = gs.open_menu([target], None)
        ms = (time.perf_counter() - t0) * 1000
        lines.append("open_menu %.0fms -> %r" % (ms, s is not None))

        def dump(items, d=0):
            for it in items:
                lines.append("  " * (d + 1) + ("----" if it.separator else
                             "%s%s%s" % (it.text, " [x]" if it.checked else "",
                                         " (絵 %dx%d)" % it.image[:2] if it.image else "")
                             + " raw=%r" % (getattr(it, "raw", None),)))
                dump(it.children, d + 1)
        if s is not None:
            dump(s.items)
            tops = [i for i in s.items if not i.separator]
            check(all(i.image for i in tops),
                  "本物の拡張の項目は絵を持つ（%r）" % [i.text for i in tops if not i.image])
            # 見た目の確認用: 本物の項目でメニューを作って画像にする（git には入らない）
            gs._current.append(s)
            os.environ.pop("MFM_NO_SHELL_EXT", None)
            _oc = gs.open_current
            gs.open_current = lambda paths, hwnd=None: s
            try:
                real = cp._gdrive_shell_actions([target])
            finally:
                gs.open_current = _oc
                os.environ["MFM_NO_SHELL_EXT"] = "1"
            m2 = QMenu()
            F()._add_integration_items(m2, real, "Google ドライブ", [target])
            m2.adjustSize()
            here0 = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            m2.grab().save(os.path.join(here0, "mfm_diag_gdrive_menu.png"))
            gs.close_current()
        check(s is not None and any(not i.separator for i in s.items),
              "本物の拡張から項目を読める（%.0fms）" % ms)
    try:
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(here, "mfm_diag_gdrive.log"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        pass
    print("\n".join(lines))

finish(not fails)
