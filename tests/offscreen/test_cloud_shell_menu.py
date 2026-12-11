# -*- coding: utf-8 -*-
"""クラウドの右クリックを純正と同じにする（ユーザー指示 2026-12-11
«GoogleDrive はアイコンや文言は純正と合わせてください»
«Dropbox・OneDrive の中のメニューが通常といっしょになってません»）。

1) 純正の右クリックから取った項目を、文言そのまま・純正の絵で出す（絵の無い項目は絵無し）。
   サブメニュー（«オフライン アクセス»）と今の状態のチェックも純正どおり
2) 項目を選ぶと純正の右クリックに実行させる（ここでは偽物で確かめる。本物は実行しない）
3) OneDrive は «常に保持／空き領域» の命令を含むまとまり、Dropbox は «Dropbox» の文言を
   含むまとまりを、区切り線ごとに丸ごと使う
4) 取れない時は従来の項目（呼び出し側）。見出しの Google Drive は «Google ドライブ»
本物の右クリック拡張を読む確認は test_cloud_shell_real.py（目印のファイルがある時だけ）。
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


I = cs.MenuItem
RED = (2, 2, b"\x00\x00\xff\xff" * 4)     # 2x2 の赤（BGRA）
DRV = (2, 2, b"\xff\x00\x00\xff" * 4)     # 2x2 の青
fake_items = [
    I("Gemini に相談", 6, image=RED),
    I("Google ドライブで開く", 0, image=DRV),
    I("リンクをクリップボードにコピー", 1, image=DRV),
    I("オフライン アクセス", -1, image=DRV, children=[
        I("オフラインで使用可能にする", 4),
        I("オンラインでのみ使用可能にする", 5, checked=True)]),
    I("空き領域を増やす", 7),
]


class FakeSession(object):
    def __init__(self):
        self.items = fake_items
        self.invoked = []

    def invoke(self, item):
        self.invoked.append(item.text)
        return True


def done_future(value):
    f = cs.Future()
    f.set(value)
    return f


def with_fake(sess, fn, fut=None):
    orig = cs.open_async
    cs.open_async = lambda service, paths, hwnd=None: fut if fut is not None else done_future(sess)
    os.environ.pop("MFM_NO_SHELL_EXT", None)
    try:
        return fn()
    finally:
        os.environ["MFM_NO_SHELL_EXT"] = "1"
        cs.open_async = orig


sess = FakeSession()
acts = with_fake(sess, lambda: cp._shell_actions("Google Drive", [r"G:\My Drive\a.ma"]))

# ── 1) 文言・絵・サブメニュー ─────────────────────────────────────
texts = [a[0] for a in acts]
check(texts == [i.text for i in fake_items], "純正の文言をそのまま並べる（%r）" % texts)
check(acts[0][2].get("image") == RED and acts[1][2].get("image") == DRV, "純正の絵をそのまま")
check(not acts[4][2].get("image") and not acts[4][2].get("icon"),
      "純正で絵の無い項目は絵無し（OneDrive の «空き領域を増やす» 等）")
off = acts[3]
kids = off[2].get("children") or []
check(off[1] is None and [k[0] for k in kids] == ["オフラインで使用可能にする",
                                                  "オンラインでのみ使用可能にする"],
      "«オフライン アクセス» はサブメニュー")
check(not kids[0][2].get("checked") and kids[1][2].get("checked"), "今の状態にチェック")

# ── 2) 実行は純正へ ─────────────────────────────────────────────
acts[2][1]()
kids[0][1]()
check(sess.invoked == ["リンクをクリップボードにコピー", "オフラインで使用可能にする"],
      "選んだ項目を純正に実行させる（%r）" % sess.invoked)

# ── メニューの組み立て ───────────────────────────────────────────
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication.instance() or QApplication([])
from ui.browser_context_menu_mixin import ContextMenuMixin as M


class F(object):
    _add_integration_items = M._add_integration_items
    _fill_when_ready = M._fill_when_ready

    def _run_integration_action(self, f, e, l, ps):
        f()


sess.invoked[:] = []
menu = QMenu()
F()._add_integration_items(menu, acts, "Google ドライブ", [r"G:\My Drive\a.ma"])
qa = menu.actions()
check([a.text() for a in qa] == texts, "メニューの文言（%r）" % [a.text() for a in qa])
check([not a.icon().isNull() for a in qa] == [True, True, True, True, False],
      "絵のある項目だけ絵")
_px = qa[0].icon().pixmap(2, 2).toImage().pixelColor(0, 0)
check((_px.red(), _px.green(), _px.blue()) == (255, 0, 0), "純正の絵をそのまま出す（%r）" % (_px.getRgb(),))
subm = qa[3].menu()
check(subm is not None, "«オフライン アクセス» はメニューの中のサブメニュー")
if subm is not None:
    sa = subm.actions()
    check([a.isChecked() for a in sa] == [False, True], "サブメニューのチェック")
    sa[1].trigger()
qa[1].trigger()
check(sess.invoked == ["オンラインでのみ使用可能にする", "Google ドライブで開く"],
      "メニューから選ぶと実行（%r）" % sess.invoked)

# ── 2b) 時間のかかるサービス（OneDrive・Dropbox）は後から差し替える ─────
def pump(ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


slow = cs.Future()
t0 = time.perf_counter()
pend = with_fake(None, lambda: cp._shell_actions("OneDrive", [r"D:\x\a.ma"],
                                                 lambda: [("従来の項目", lambda: None)]), fut=slow)
waited = (time.perf_counter() - t0) * 1000
check(len(pend) == 1 and pend[0][2].get("pending") and pend[0][2].get("enabled") is False,
      "間に合わなければ «読み込み中…» の項目（%r）" % [p[0] for p in pend])
check(waited < 600, "メニューを長く止めない（%.0fms）" % waited)
m3 = QMenu()
F()._add_integration_items(m3, pend, "OneDrive", [r"D:\x\a.ma"])
check([a.text() for a in m3.actions()] == [pend[0][0]] and not m3.actions()[0].isEnabled(),
      "読み込み中は押せない項目だけ")
slow.set(FakeSession())
pump(300)
check([a.text() for a in m3.actions()] == texts, "出来たら純正の項目に差し替える（%r）"
      % [a.text() for a in m3.actions()])

slow2 = cs.Future()
pend2 = with_fake(None, lambda: cp._shell_actions("Dropbox", [r"D:\x\a.ma"],
                                                  lambda: [("従来の項目", lambda: None)]), fut=slow2)
m4 = QMenu()
F()._add_integration_items(m4, pend2, "Dropbox", [r"D:\x\a.ma"])
slow2.set(None)
pump(300)
check([a.text() for a in m4.actions()] == ["従来の項目"], "取れなかったら従来の項目に差し替える")

slow3 = cs.Future()
pend3 = with_fake(None, lambda: cp._shell_actions("Dropbox", [r"D:\x\a.ma"]), fut=slow3)
m5 = QMenu()
F()._add_integration_items(m5, pend3, "Dropbox", [r"D:\x\a.ma"])
m5.deleteLater()
pump(50)
slow3.set(FakeSession())
pump(200)
check(True, "メニューが先に消えても落ちない")

# ── 3) まとまりの選び方 ──────────────────────────────────────────
def mk(text, verb=""):
    it = I(text, 1)
    it.verb = verb
    return it


S = I(separator=True)
whole = [mk("開く(&O)", "open"), mk("クイック アクセスにピン留めする(&Q)", "pintohome"), S,
         mk("このデバイス上に常に保持する", "MakeAvailableOffline"),
         mk("空き領域を増やす", "MakeAvailableOnline"), mk("共有(&S)", "{x}"),
         mk("リンクのコピー", "{y}"), S,
         mk("Dropbox リンクをコピー（&L）", "{a}"), mk("共有…", "{b}"),
         mk("オンラインのみにする", "{c}"), S, mk("7-Zip"), S, mk("プロパティ(&R)", "properties")]
groups = cs.split_groups(whole)
check(len(groups) == 5, "区切り線でまとまりに分ける（%d）" % len(groups))
od = [g for g in groups if cs.GROUP_PICKERS["OneDrive"](g)]
check(len(od) == 1 and [i.text for i in od[0]] == ["このデバイス上に常に保持する", "空き領域を増やす",
                                                   "共有(&S)", "リンクのコピー"],
      "OneDrive は «常に保持／空き領域» の命令を含むまとまりを丸ごと")
db = [g for g in groups if cs.GROUP_PICKERS["Dropbox"](g)]
check(len(db) == 1 and [i.text for i in db[0]][0].startswith("Dropbox"),
      "Dropbox は «Dropbox» を含むまとまりを丸ごと")
en = [mk("Always keep on this device", "MakeAvailableOffline"), mk("Free up space", "MakeAvailableOnline")]
check(cs.GROUP_PICKERS["OneDrive"](en), "OneDrive は言語に依らない（命令名で選ぶ）")

# ── 4) 取れない時 ──────────────────────────────────────────────
check(with_fake(None, lambda: cp._shell_actions("OneDrive", [r"D:\x\a.ma"])) == [], "取れなければ空")
check(cs.open_for_service("Unknown", [r"D:\x\a.ma"]) is None, "知らないサービスは None")
check(cs.open_menu([]) is None, "対象なしは None")
if os.name != "nt":
    check(cs.open_for_service("OneDrive", [r"D:\x\a.ma"]) is None and cs.find_handler_clsids() == [],
          "Windows 以外は何もしない")
import inspect
from core.integrations import manager as _mgr
check("Google ドライブ" in inspect.getsource(_mgr.IntegrationManager.actions_for), "見出しは «Google ドライブ»")

finish(not fails)
