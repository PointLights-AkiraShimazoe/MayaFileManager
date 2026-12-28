# -*- coding: utf-8 -*-
"""Update ボタン（ユーザー指示 2026-12-12）:
«リリース版でアップデートが検知されたら、ヘルプの右に Update ボタン。押すと exe を
  ダウンロードして実行、更新されたら MFM を再起動、exe は削除»

1) 版の比較・リリースの読み取り・SHA256SUMS の読み取り
2) ダウンロードは SHA256SUMS と照合し、違えば実行しない。キャンセルできる
3) 入れ替えはインストーラ（/SILENT /MFMRELAUNCH=1）。入れ終わったら起動し直す
4) ボタンは新しい版がある時だけ、«ヘルプ» の右に出る
5) インストール版: 押すとダウンロード → インストーラを起動 → Manager を終了
   zip 版・開発版: リリースのページを開く
6) 試験・Maya の中では GitHub へ確認に行かない
ネットワーク・インストーラ・ブラウザには触らない（全部差し替える）。
"""
from _common import *  # noqa: F401,F403
from _common import finish
import hashlib
import io
import os
import time

from core import updater as up

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


# ── 1) ─────────────────────────────────────────────────────────────
check(up.parse_version("v0.9.33") == (0, 9, 33) and up.parse_version("0.10") == (0, 10), "版を読む")
check(up.parse_version("abc") is None, "読めない版は None")
check(up.is_newer("v0.9.34", "0.9.33") and up.is_newer("v0.10.0", "0.9.33"), "新しい版を見分ける（0.10 > 0.9）")
check(not up.is_newer("v0.9.33", "0.9.33") and not up.is_newer("v0.9.32", "0.9.33"), "同じ・古い版は出さない")
check(up.is_newer("v1.0", "0.9.99") and not up.is_newer("v0.9.33", "0.9.33.0"), "桁数が違っても比べられる")
REL = {"tag_name": "v0.9.34", "draft": False, "prerelease": False,
       "html_url": "https://github.com/x/y/releases/tag/v0.9.34",
       "assets": [{"name": "MayaFileManager_v0.9.34_Setup.exe", "browser_download_url": "https://e/Setup.exe"},
                  {"name": "MayaFileManager_v0.9.34_windows.zip", "browser_download_url": "https://e/w.zip"},
                  {"name": "SHA256SUMS.txt", "browser_download_url": "https://e/SHA256SUMS.txt"}]}
info = up.pick_assets(REL)
check(info and info["tag"] == "v0.9.34" and info["setup_url"].endswith("Setup.exe")
      and info["sums_url"].endswith("SHA256SUMS.txt"), "リリースから Setup と SHA256SUMS を拾う（%r）" % (info,))
check(up.pick_assets(dict(REL, prerelease=True)) is None and up.pick_assets(dict(REL, draft=True)) is None,
      "下書き・プレリリースは更新に使わない")
check(up.pick_assets(dict(REL, assets=[])) is None, "Setup が無いリリースは使わない")
sums = up.parse_sums("%s  MayaFileManager_v0.9.34_Setup.exe\n%s *dir/w.zip\n" % ("a" * 64, "B" * 64))
check(sums == {"MayaFileManager_v0.9.34_Setup.exe": "a" * 64, "w.zip": "b" * 64}, "SHA256SUMS を読む（%r）" % (sums,))

# ── 2) ダウンロード ─────────────────────────────────────────────────
import tempfile
tmpd = tempfile.mkdtemp(prefix="mfm_upd_")
up.work_dir = lambda: tmpd
PAYLOAD = b"MZ" + os.urandom(600000)


class FakeResp(io.BytesIO):
    def __init__(self, data):
        io.BytesIO.__init__(self, data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def fake_get(good=True):
    def _g(url, timeout=15):
        if url.endswith("SHA256SUMS.txt"):
            h = hashlib.sha256(PAYLOAD if good else b"other").hexdigest()
            return FakeResp(("%s  MayaFileManager_v0.9.34_Setup.exe\n" % h).encode())
        return FakeResp(PAYLOAD)
    return _g


info2 = dict(info, setup_url="https://e/MayaFileManager_v0.9.34_Setup.exe")
orig_get = up._get
up._get = fake_get(True)
seen = []
p = up.download(info2, progress=lambda d, t: seen.append((d, t)))
check(os.path.isfile(p) and open(p, "rb").read() == PAYLOAD and seen and seen[-1][0] == len(PAYLOAD),
      "落として照合が合えば Setup を置く")
up._get = fake_get(False)
try:
    up.download(info2)
    check(False, "照合が合わなければ失敗する")
except RuntimeError:
    check(not os.path.exists(os.path.join(tmpd, "MayaFileManager_v0.9.34_Setup.exe.part")),
          "照合が合わなければ失敗し、途中のファイルも残さない")
up._get = fake_get(True)
try:
    up.download(info2, cancelled=lambda: True)
    check(False, "キャンセルできる")
except up.Cancelled:
    check(True, "キャンセルできる")
up._get = orig_get

# ── 3) 入れ替えはインストーラに任せる ─────────────────────────────────
import subprocess as _sp
_pops = []
_orig_popen = _sp.Popen
_sp.Popen = lambda args, **k: _pops.append((args, k))
try:
    up.run_installer(r"C:\Temp\MayaFileManager_update\MayaFileManager_v0.9.34_Setup.exe")
finally:
    _sp.Popen = _orig_popen
check(len(_pops) == 1 and _pops[0][0][0].endswith("_Setup.exe")
      and "/SILENT" in _pops[0][0] and "/MFMRELAUNCH=1" in _pops[0][0] and "/SUPPRESSMSGBOXES" in _pops[0][0],
      "Setup を /SILENT /MFMRELAUNCH=1 で起動する（%r）" % (_pops[0][0] if _pops else None,))
check(not any("powershell" in str(a).lower() for a, _k in _pops), "PowerShell などの後始末役は使わない")
_iss = open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "build_tools", "installer.iss"), encoding="utf-8").read()
check("Check: MfmRelaunch" in _iss and "{param:MFMRELAUNCH|0}" in _iss,
      "インストーラは /MFMRELAUNCH=1 の時だけ入れ終わったら起動し直す")
check(up.cleanup_leftovers() is None and not os.path.isdir(tmpd), "起動時に前回の残りを消す")

# ── 4) 5) ボタン ────────────────────────────────────────────────────
from core.compat import QApplication, QMainWindow, QMenuBar, Qt
app = QApplication.instance() or QApplication([])
from ui.update_ui import UpdateController
import ui.update_ui as uu


def pump(ms=200):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


win = QMainWindow()
mb = QMenuBar(win)
for t in ("ファイル", "編集", "ヘルプ"):
    mb.addMenu(t)
win.setMenuBar(mb)
from ui.dcc_header import ActionBlock
blk = ActionBlock()
blk.setParent(win)
blk.resize(blk.sizeHint())
win.resize(800, 300)
win.show()
ctl = UpdateController(win, blk, relayout=lambda: blk.resize(blk.sizeHint()))
pump()
check(not ctl.btn.isVisible(), "新しい版が無い間はボタンを出さない")
_w0 = blk.sizeHint().width()
check(_w0 == ActionBlock().sizeHint().width(),
      "出していない間は幅に数えない（ヘッダの中央寄せを変えない）")
ctl._on_found(info)
pump()
check(ctl.btn.isVisible() and ctl.btn.text() == "Update" and "v0.9.34" in ctl.btn.toolTip(),
      "新しい版があれば Update ボタン（%r）" % (ctl.btn.toolTip(),))
_right = ctl.btn.mapTo(blk, ctl.btn.rect().topRight()).x()
check(0 < blk.cleanup_label.mapTo(blk, blk.cleanup_label.rect().topLeft()).x() - _right < 20,
      "ボタンはシーンクリーンアップのすぐ左")
ctl._on_found(None)
pump()
check(not ctl.btn.isVisible() and blk.sizeHint().width() == _w0, "無くなれば隠し、幅も元に戻る")
ctl._on_found(info)

opened = []
import webbrowser
orig_open = webbrowser.open
webbrowser.open = lambda u, *a, **k: opened.append(u)
up.can_self_update = lambda: False
ctl.btn.click()
pump()
webbrowser.open = orig_open
check(opened == [info["page"]], "zip 版・開発版はリリースのページを開く（%r）" % (opened,))

calls = []
up.can_self_update = lambda: True
up.installed_exe = lambda: r"C:\Apps\MayaFileManager\MayaFileManager.exe"
# 2026-12-18（ユーザー報告: 404）: 押した時に最新を聞き直し、差し替わっていればそちらを落とす
fresh = dict(info, tag="v0.9.99", setup_url="https://x/MayaFileManager_v0.9.99_Setup.exe")
up.check_for_update = lambda timeout=15: fresh
got = []
up.download = lambda inf, progress=None, cancelled=None, timeout=30: (got.append(inf["tag"]), progress(5, 10), r"C:\Temp\u\Setup.exe")[2]
up.run_installer = lambda setup: calls.append(("installer", setup))
closed = []
win.close = lambda: closed.append("close")
uu_quit = []
import core.compat as cc
orig_quit = QApplication.quit
QApplication.quit = staticmethod(lambda: uu_quit.append("quit"))
try:
    ctl.btn.click()
    pump(800)
finally:
    QApplication.quit = orig_quit
check(calls == [("installer", r"C:\Temp\u\Setup.exe")],
      "インストール版は落とした Setup でインストーラを起動（%r）" % (calls,))
check(closed == ["close"] and uu_quit == ["quit"], "インストーラに任せて Manager を終了する（%r %r）" % (closed, uu_quit))
check(got == ["v0.9.99"], "押した時に聞き直した最新を落とす（%r）" % (got,))

# 見つけた版が取り下げられ、今が最新なら落とさずに知らせる
import ui.update_ui as _uu
infos = []
_uu_qmb = __import__("core.compat", fromlist=["QMessageBox"]).QMessageBox
_orig_info = _uu_qmb.information
_uu_qmb.information = staticmethod(lambda *a, **k: infos.append(a[2]))
up.check_for_update = lambda timeout=15: None
up.fetch_latest = lambda timeout=15: {"tag": "v0.9.36"}
got.clear(); ctl._busy = False; ctl._info = info
try:
    ctl.start_update()
    pump(800)
finally:
    _uu_qmb.information = _orig_info
check(got == [] and infos and not ctl.btn.isVisible(), "取り下げで最新なら落とさず、ボタンを消す（%r）" % (infos,))

# ── 6) 確認に行かない時 ────────────────────────────────────────────
ctl2 = UpdateController(win, blk)
ctl2.start(first_delay_ms=10)
check(not ctl2._timer.isActive(), "試験（MFM_NO_UPDATE_CHECK）では確認に行かない")

# ── 7) 窓を前に出した時の確かめ直し（r156）────────────────────────
ctl3 = UpdateController(win, blk)
calls3 = []
_orig_ca = up.check_async
up.check_async = lambda cb: calls3.append(1)
try:
    check(not ctl3.check_if_stale(now=1000.0), "start 前（試験・Maya の中）は確かめない")
    ctl3._started = True
    check(ctl3.check_if_stale(now=1000.0) and len(calls3) == 1, "まだ確かめていなければ確かめる")
    t0 = ctl3._last_check
    check(not ctl3.check_if_stale(now=t0 + up.RECHECK_ON_ACTIVATE_S - 1) and len(calls3) == 1,
          "前回から 15 分経っていなければ確かめない")
    check(ctl3.check_if_stale(now=t0 + up.RECHECK_ON_ACTIVATE_S + 1) and len(calls3) == 2,
          "15 分以上経っていれば確かめる")
    ctl3._last_check = None
    ctl3._busy = True
    check(not ctl3.check_if_stale(now=1.0), "更新の最中は確かめない")
    ctl3._busy = False
    from core.compat import QtCore as _QC
    ctl3._last_check = None
    n = len(calls3)
    ctl3.eventFilter(win, _QC.QEvent(_QC.QEvent.WindowActivate))
    check(len(calls3) == n + 1, "窓が前に出た（WindowActivate）時に確かめる")
finally:
    up.check_async = _orig_ca
check(up.RECHECK_ON_ACTIVATE_S == 15 * 60, "確かめ直しの間隔は 15 分")

from ui import main_window as _mw
import inspect
check("not self._inside_maya" in inspect.getsource(_mw.MainWindow.__init__), "Maya の中では出さない")

finish(not fails)
