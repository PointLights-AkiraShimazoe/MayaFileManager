# -*- coding: utf-8 -*-
"""r157（ユーザー報告・指示 2026-12-02）

1) Perforce のファイルなのに «読み取り専用を解除して保存» しか出なかった。
   Maya が読み込み中で、見張りを入れた時の応答が空 → Manager が «入った» と数えず、
   接続の表（_mfm_p4）を Maya に渡さないまま終わっていた。Maya 側は «Perforce が無い»
   と判断して、チェックアウトの選択肢を出さなかった。
   → 応答が空なら入れ直す／表が無くても Maya 側で p4 を探す。
2) Manager の p4 where にファイルのパスを渡すと、作業フォルダにファイルを指定して
   «ディレクトリ名が無効です» で実行すらできていなかった。
3) スクリプトエディターで Manager の行と Maya の行を見分けられるようにする。
4) ヘルプ › ログを書き出して報告（メールのみ。フォルダ名・ファイル名は既定で伏せる）。
"""
import io
import os
import stat
import sys
import time
import zipfile

from _common import *  # noqa: F401,F403
from _common import app, sm, tmpdir, finish, run, QTest

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def s1():
    d = tmpdir()
    # ── 1a) p4 を自分で探す ────────────────────────────────────
    from core import save_target_guard as sg
    if os.name == "nt":
        fake = os.path.join(d, "p4.bat")
        io.open(fake, "w").write("@echo off\r\necho fake\r\n")
    else:
        fake = os.path.join(d, "p4")
        io.open(fake, "w").write("#!/bin/sh\necho fake\n")
        os.chmod(fake, 0o755)
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = d + os.pathsep + old_path
    try:
        hit = sg.find_p4_exe()
    finally:
        os.environ["PATH"] = old_path
    check(hit and os.path.normcase(os.path.dirname(hit)) == os.path.normcase(d),
          "接続の表が無くても p4 を見つける（%r）" % (hit,))
    check(sg.choice_keys(None, True)[0] == "co",
          "Perforce の状態が分からない時は «チェックアウトして保存» が先頭")
    from core import maya_save_watch as sw
    src = sw._maya_source("C:/x/log.txt", "ja")
    compile(src, "<maya>", "exec")
    check("find_p4_exe()" in src and "def find_p4_exe" in src,
          "Maya 側の見張りも表が無い時に p4 を探す")
    check(sw.VERSION >= 8, "見張りの版を上げた（起動中の Maya にも入れ直される）")

    # ── 1b) 応答が空なら入れ直し、表も渡す ─────────────────────
    import ui.main_window_dcc as mwd
    import threading
    replies = [(True, ""), (True, "save-watch: already")]
    sent = []
    on_main = []

    class _FB:
        def __init__(self, port):
            pass

        def send_python(self, code, timeout=1.0, tag=""):
            sent.append(code)
            on_main.append(threading.current_thread() is threading.main_thread())
            if "_mfm_p4" in code and "_mfm_save_watch" not in code:
                return True, "p4-table"
            return replies.pop(0) if replies else (True, "save-watch: already")

    _ob = mwd.MayaBridge
    mwd.MayaBridge = _FB
    try:
        class _Host:
            _sm = sm
            ARM_RETRY_SEC = 0.05
            ARM_RETRY_MAX = 5
            _push_p4_table = mwd.MainWindowDccMixin._push_p4_table
            _retry_arm_save_watch = mwd.MainWindowDccMixin._retry_arm_save_watch

            def _arm_save_watch(self, port, pid):
                return mwd.MainWindowDccMixin._arm_save_watch(self, port, pid)
        h = _Host()
        h._arm_save_watch(20261, 4321)
        for _i in range(400):            # 初回は連携の準備で数秒かかる
            QTest.qWait(25)
            if any("_mfm_p4" in c and "_mfm_save_watch" not in c for c in sent):
                break
        check((20261, 4321) in h.__dict__.get("_save_watch_armed", set()),
              "応答が空でも入れ直して «入った» になる")
        check(len(on_main) >= 2 and not any(on_main[1:]),
              "入れ直しは画面の処理（メインスレッド）で動かない（%r）" % (on_main,))
        check(any("_mfm_p4" in c and "_mfm_save_watch" not in c for c in sent),
              "入れ直した後に接続の表も渡す（%r）" % [c[:50] for c in sent])
    finally:
        mwd.MayaBridge = _ob

    # ── 2) p4 where にファイル ─────────────────────────────────
    from core.integrations import p4_provider as pp
    f = os.path.join(d, "scene.ma")
    io.open(f, "w").write("x")
    calls = []
    _orun = pp.run
    pp.run = lambda cmd, cwd=None, timeout=8.0, input_text=None: (
        calls.append((cmd, cwd)) or (0, "... clientFile //ws/scene.ma", ""))
    try:
        prov = pp.P4Provider.__new__(pp.P4Provider)
        prov.p4 = "p4"
        prov.conn_args_for = lambda _d: []
        prov.log = None
        ok = prov._in_client_view(f)
    finally:
        pp.run = _orun
    check(ok and calls and calls[0][1] == d and calls[0][0][-1] == f,
          "ファイルを渡した時は作業フォルダを親にして、そのファイルを聞く（%r）" % (calls[:1],))
    from core.integrations import base as ib
    rc, out, err = ib.run([sys.executable, "-c", "print(42)"], cwd=f, timeout=30)
    check(rc == 0 and "42" in out, "作業フォルダにファイルが来ても実行はする（rc=%r）" % rc)

    # ── 3) スクリプトエディターの区切り ───────────────────────────
    from core import maya_open_guard as og
    t = og.texts()
    check("begin" in t and "end_ok" in t and "%s" in t["begin"], "開く前後の区切りの文言がある")
    check(og.SRC.count("[Maya File Manager]") >= 3, "Manager の行は «[Maya File Manager]» で始まる")
    compile(og.SRC, "<maya>", "exec")

    # ── 4) ログを書き出して報告 ───────────────────────────────
    from core import log_report as lr
    base = os.path.join(d, "appdir")
    os.makedirs(os.path.join(base, "logs"))
    io.open(os.path.join(base, "logs", "mfm_new.log"), "w").write("new\n")
    big = os.path.join(base, "logs", "mfm_big.log")
    io.open(big, "w").write(("x" * 99 + "\n") * 5000)
    old = os.path.join(base, "logs", "mfm_old.log")
    io.open(old, "w").write("old\n")
    t0 = time.time() - 10 * 86400
    os.utime(old, (t0, t0))
    io.open(os.path.join(base, "error.log"), "w").write("err\n")
    z = lr.make_zip(os.path.join(d, "out"), base=base, per_file_max=20000)
    names = zipfile.ZipFile(z).namelist()
    check(z.endswith(".zip") and "system_info.txt" in names and "logs/mfm_new.log" in names
          and "error.log" in names, "直近のログとエラーが入る（%r）" % names)
    check("logs/mfm_old.log" not in names, "古いログは入れない")
    check(len(zipfile.ZipFile(z).read("logs/mfm_big.log")) < 25000, "大きいログは末尾だけ")
    check(not hasattr(lr, "issue_url") and not hasattr(lr, "ISSUE_NEW_URL"),
          "GitHub への報告は無い（内容が公開されるため。2026-12-04 の指示）")
    m = lr.mailto_url(z)
    check(m.startswith("mailto:akira-shimazoe@pointlights.co.jp?"), "メールの宛先")
    # フォルダ名・ファイル名を伏せる（既定）
    secret = "C:/GameStudio/Projects/SecretShow/Seq01/c001/Anim/hero_c001.ma"
    io.open(os.path.join(base, "logs", "mfm_new.log"), "w").write("open %s\nopen %s\n" % (secret, secret))
    zm = lr.make_zip(os.path.join(d, "masked"), base=base)
    txt = zipfile.ZipFile(zm).read("logs/mfm_new.log").decode("utf-8")
    check("SecretShow" not in txt and "hero_c001" not in txt and "GameStudio" not in txt,
          "既定はフォルダ名・ファイル名を伏せる（%r）" % txt[:80])
    lines = txt.splitlines()
    check(len(lines) == 2 and lines[0] == lines[1] and lines[0].endswith(".ma") and "C:/" in lines[0],
          "同じパスは同じ記号、ドライブと拡張子は残す（%r）" % lines[:1])
    # 実機 2026-12-05: 伏せた zip に案件名が残っていた経路をすべて塞ぐ
    leak = ("[10:00:00 pid=1] p4: fstat ws='hero.a_PC01-SecretShow' dir='A:\\SecretShow\\Assets'\r\n"
            "K_CHR_Heroine'\r\n"                                   # 行が割れた名前の切れ端
            "[10:00:01] send tag='開く CHR_SecretDance.ma' thread=x\r\n"  # パスの無いファイル名
            "[10:00:02] p4: where 'P:\\Shared drives\\SecretGeneral' rc=1\r\n"  # 空白入りのフォルダ
            "[10:00:03] add //depot/master/SecretAssets/CHR/a.py#1\r\n"  # デポのパス
            "[10:00:04] code 'try:\\n    pass'\r\n")              # «y:\» はドライブではない
    io.open(os.path.join(base, "logs", "mfm_leak.log"), "w", encoding="utf-8", newline="").write(leak)
    zl = lr.make_zip(os.path.join(d, "leak"), base=base)
    lt = zipfile.ZipFile(zl).read("logs/mfm_leak.log").decode("utf-8")
    for kw in ("SecretShow", "hero.a", "PC01", "Heroine", "SecretDance", "SecretGeneral", "SecretAssets"):
        check(kw not in lt, "伏せた zip に «%s» が残らない（%r）" % (kw, lt[:200]))
    check("try:\\n    pass" in lt, "コードの «try:\\n» は壊さない（%r）" % lt[-60:])
    zp = lr.make_zip(os.path.join(d, "plain"), base=base, mask=False)
    check("SecretShow" in zipfile.ZipFile(zp).read("logs/mfm_new.log").decode("utf-8"),
          "伏せない時はそのまま")
    from urllib.parse import unquote
    body_plain = unquote(lr.mailto_url(zp, True, masked=False))
    body_mask = unquote(lr.mailto_url(zm, True, masked=True))
    check("伏せていません" in body_plain and "秘密保持" in body_plain,
          "伏せない時のメールには «伏せていない・同意して送る» の事実だけを書く")
    check("伏せてあります" in body_mask, "伏せた時のメールにその旨を書く")

    from ui.main_window import MainWindow
    import core.file_operations as fo
    w = MainWindow(settings_manager=sm)
    texts = []
    for a in w._menubar.actions():
        mm = a.menu()
        if mm is not None and mm.title() in ("ヘルプ", "Help"):
            texts = [x.text() for x in mm.actions()]
    check(any("報告" in x or "Report" in x for x in texts), "ヘルプに «ログを書き出して報告»（%r）" % texts)
    _rev = fo.reveal_in_explorer
    fo.reveal_in_explorer = lambda p: None
    try:
        res = w._report_with_logs(dest=os.path.join(d, "menu_out.zip"), choice="zip")
    finally:
        fo.reveal_in_explorer = _rev
    check(res and os.path.isfile(res[0]) and res[1] is None, "書き出しのみで zip ができる")
    # メールアプリが開けない時はクリップボードへ（実機 2026-12-04 «メールは開きませんでした»）
    from core.compat import QtGui as _QG, QMessageBox as _QMB, QApplication as _QA
    _open, _info = _QG.QDesktopServices.openUrl, _QMB.information
    infos = []
    _QG.QDesktopServices.openUrl = staticmethod(lambda url: False)
    _QMB.information = staticmethod(lambda *a, **k: infos.append(a))
    fo.reveal_in_explorer = lambda p: None
    try:
        res2 = w._report_with_logs(dest=os.path.join(d, "mail_out.zip"), choice="mail", mask=True)
    finally:
        _QG.QDesktopServices.openUrl, _QMB.information = _open, _info
        fo.reveal_in_explorer = _rev
    clip = _QA.clipboard().text()
    check(res2 and "akira-shimazoe@pointlights.co.jp" in clip and "伏せてあります" in clip,
          "メールアプリが開けなくても宛先・件名・本文を写せる")
    # 伏せない時の一文は、メールアプリが開けても必ずクリップボードに入る（実機 2026-12-06 «4 でません»）
    _QG.QDesktopServices.openUrl = staticmethod(lambda url: True)
    _QMB.information = staticmethod(lambda *a, **k: infos.append(a))
    # 2026-12-11: ここだけ reveal_in_explorer を差し替えておらず、本物のエクスプローラーが
    # 一時フォルダを開き、後始末で消えたフォルダに «場所が利用できません» が人の画面に出ていた
    revealed = []
    fo.reveal_in_explorer = lambda p: revealed.append(p)
    try:
        w._report_after_zip(res2[0], "mail", False, True, interactive=False)
    finally:
        _QG.QDesktopServices.openUrl, _QMB.information = _open, _info
        fo.reveal_in_explorer = _rev
    check(revealed == [res2[0]], "書き出した zip の場所を開く（テストでは差し替え）")
    clip = _QA.clipboard().text()
    check("伏せていません" in clip, "伏せない時の本文をクリップボードに入れる（テスト用の流れ）")
    # 伏せない時は書き出す前に同意を取る（2026-12-06 «本文にしれっと書いても許可にならない»）
    import ui.main_window as _mw0
    _ex0 = _mw0.QMessageBox.exec
    asked = []

    def _cancel_exec(box):
        asked.append(box.informativeText())
        return 0
    _mw0.QMessageBox.exec = _cancel_exec
    try:
        ok_consent = w._confirm_unmasked_report()
    finally:
        _mw0.QMessageBox.exec = _ex0
    check(ok_consent is False and asked and "許可" in asked[0] and "秘密保持" in asked[0],
          "伏せない時は «許可・同意» を聞き、同意しなければ書き出さない（%r）" % asked[:1])
    # 最後の窓: 本文を見える状態で出し、コピーのボタン
    from ui.report_dialog import ReportMailDialog
    rd = ReportMailDialog(res2[0], "本文テスト", opened=False)
    check(rd.body.toPlainText() == "本文テスト" and rd.body.isReadOnly() and not rd.body.isHidden()
          and "コピー" in rd.message.text(), "メールアプリが開けない時は本文を見せてコピーさせる")
    ro = ReportMailDialog(res2[0], "本文テスト", opened=True)
    check(ro.body.isHidden() and "コピー" not in ro.message.text() and "記入" in ro.message.text(),
          "メールアプリが本文入りで開いた時は «確かめて記入して送る» だけ（貼り付けさせない）")
    ro.close()
    rd.copy()
    check(_QA.clipboard().text() == "本文テスト", "コピーのボタンで本文がクリップボードに入る")
    rd.close()
    # 書き出しは画面の処理（メインスレッド）で動かさない（実機 2026-12-05 に 6.7 秒止まった）
    import threading
    seen_threads = []
    _mz = lr.make_zip
    lr.make_zip = lambda dest, mask=True, **k: (seen_threads.append(threading.current_thread().name),
                                                _mz(dest, base=base, mask=mask))[1]
    fo.reveal_in_explorer = lambda p: None
    try:
        import ui.main_window as _mw
        _box_exec = _mw.QMessageBox.exec
        clicks = []

        def _fake_exec(box):
            # 最初の窓では «ログ書き出しのみ» を押す。完了後の窓は出ない（書き出しのみ）
            for b in box.buttons():
                if b.text() in ("ログ書き出しのみ", "Export logs only"):
                    clicks.append(b.text())
                    box._clicked = b
            return 0
        _mw.QMessageBox.exec = _fake_exec
        _mw.QMessageBox.clickedButton = lambda box: getattr(box, "_clicked", None)
        import ui.dialog_util as _du
        _psf = _du.pick_save_file
        _du.pick_save_file = lambda *a, **k: (os.path.join(d, "async_out.zip"), "")
        w._report_with_logs()
        for _i in range(200):
            QTest.qWait(25)
            if os.path.isfile(os.path.join(d, "async_out.zip")):
                break
        QTest.qWait(100)
    finally:
        lr.make_zip = _mz
        _mw.QMessageBox.exec = _box_exec
        del _mw.QMessageBox.clickedButton
        _du.pick_save_file = _psf
        fo.reveal_in_explorer = _rev
    check(clicks and os.path.isfile(os.path.join(d, "async_out.zip")) and seen_threads
          and seen_threads[0] != "MainThread", "ログの書き出しは別のスレッドで動く（%r）" % seen_threads)
    w.close()
    finish(not fails)


run(s1, delay=300)
