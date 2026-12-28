# -*- coding: utf-8 -*-
"""アプリの更新（2026-12-12、ユーザー指示）:

    「リリース版でのアップデートが検知された場合に、メニューの «ヘルプ» の右に
      Update ボタンが出る様に。Update を押すと、exe をダウンロードして実行、
      更新されたら MFM の再起動ののち、exe は削除」

流れ:
1. 起動の少し後（とその後 6 時間ごと）に GitHub の最新リリースを見る（API・認証なし）。
   今の版より新しければ Update ボタンを出す。下書き・プレリリースは «最新» に含まれない。
2. Update を押す → Setup.exe を一時フォルダへダウンロードし、同じリリースの
   SHA256SUMS.txt と照合する（壊れた・すり替わったファイルは実行しない）。
3. Setup.exe を /SILENT（進み具合だけ出る・質問なし）と /MFMRELAUNCH=1 で起動し、
   Manager は終了する。インストーラは起動中の Manager が残っていれば閉じてから入れ替え、
   入れ終わったら Manager を起動し直す（build_tools/installer.iss の [Run]）。
4. 起動し直した Manager が、ダウンロードした Setup.exe とフォルダを消す
   （cleanup_leftovers。起動直後と、インストーラが終わりきった頃の 2 回）。

インストーラは «ユーザーごと» のインストール（PrivilegesRequired=lowest）なので管理者の
確認は出ない。インストール済みの Manager でだけ動く（アンインストーラ unins000.exe が隣に
あるもの）。zip 版・開発版（run_dev）では、ボタンはリリースのページを開く。

開発中の確認用: 環境変数 MFM_UPDATE_TEST=1 で «今の版を 0.0.0 とみなす»（ボタンを出し、
インストール済みの Manager があれば押した時に本当に入れ替える）。
起動し直しは /MFMRELAUNCH に対応したインストーラ（v0.9.34 以降）だけが行う。
"""
from core import child_launch as _cl
from core.diag import swallow as _swallow
from core.i18n import tr

import hashlib
import json
import os
import re
import sys
import tempfile
import threading

REPO = "PointLights-AkiraShimazoe/MayaFileManager"
API_LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
RELEASES_PAGE = "https://github.com/%s/releases/latest" % REPO
APP_ID = "{E4A2F3B1-7C9D-4E5F-A8B0-123456789ABC}"     # build_tools/installer.iss の AppId
EXE_NAME = "MayaFileManager.exe"
WORK_DIR_NAME = "MayaFileManager_update"
CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000
# r156（2026-12-19、ユーザー指示）: 窓を前に出した時も、前回の確認からこれ以上経っていれば
# 確かめ直す。起動時と 6 時間ごとだけだと、急ぎの修正版が数時間届かなかった。
RECHECK_ON_ACTIVATE_S = 15 * 60


def _log(msg):
    try:
        from core.log_dir import user_log_dir
        import datetime
        p = os.path.join(user_log_dir(), "mfm_update.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


# ── 版の比較 ────────────────────────────────────────────────────────────
def parse_version(text):
    """'v0.9.33' / '0.9.33' → (0, 9, 33)。読めなければ None。"""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(text or ""))
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def is_newer(remote, local):
    r, l = parse_version(remote), parse_version(local)
    if r is None or l is None:
        return False
    n = max(len(r), len(l))
    return r + (0,) * (n - len(r)) > l + (0,) * (n - len(l))


def current_version():
    if os.environ.get("MFM_UPDATE_TEST"):
        return "0.0.0"
    from core.version import __version__
    return __version__


# ── 最新リリースの取得 ───────────────────────────────────────────────
def pick_assets(release):
    """GitHub の release の JSON から {tag, setup_url, sums_url, page}。Setup が無ければ None。"""
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    tag = release.get("tag_name") or ""
    setup = sums = ""
    for a in release.get("assets") or []:
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if name.lower().endswith("_setup.exe"):
            setup = url
        elif name.lower().startswith("sha256sums"):
            sums = url
    if not tag or not setup:
        return None
    return {"tag": tag, "setup_url": setup, "sums_url": sums,
            "page": release.get("html_url") or RELEASES_PAGE}


def _get(url, timeout=15):
    import urllib.request
    req = urllib.request.Request(url, headers={
        "User-Agent": "MayaFileManager-updater", "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_latest(timeout=15):
    """最新リリース（pick_assets の形）。取れなければ None。"""
    try:
        with _get(API_LATEST, timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        _log("最新リリースを取れない %r" % (e,))
        return None
    return pick_assets(data)


def check_for_update(timeout=15):
    """今より新しいリリースがあれば pick_assets の形、無ければ None。"""
    info = fetch_latest(timeout)
    if info and is_newer(info["tag"], current_version()):
        _log("新しい版 %s（今 %s）" % (info["tag"], current_version()))
        return info
    return None


# ── どこへ入っているか ────────────────────────────────────────────────
def installed_exe():
    """インストール済みの Manager の exe（無ければ ""）。"""
    if getattr(sys, "frozen", False):
        exe = sys.executable
        if os.path.isfile(os.path.join(os.path.dirname(exe), "unins000.exe")):
            return exe
    if os.name != "nt":
        return ""
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\%s_is1" % APP_ID
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, key) as k:
                    loc = str(winreg.QueryValueEx(k, "InstallLocation")[0] or "")
            except OSError:
                continue
            exe = os.path.join(loc, EXE_NAME)
            if os.path.isfile(exe):
                return exe
    except Exception as _e:
        _swallow(_e, "core/updater.py installed_exe")
    return ""


def can_self_update():
    """押したらその場で入れ替えられるか（インストール版、または確認用の MFM_UPDATE_TEST）。"""
    if os.name != "nt":
        return False
    if getattr(sys, "frozen", False):
        return bool(installed_exe()) and installed_exe() == sys.executable
    return bool(os.environ.get("MFM_UPDATE_TEST")) and bool(installed_exe())


def work_dir():
    return os.path.join(tempfile.gettempdir(), WORK_DIR_NAME)


def cleanup_leftovers():
    """前回の更新の残り（ダウンロードした Setup.exe など）を消す。起動時に呼ぶ。"""
    d = work_dir()
    if not os.path.isdir(d):
        return
    import shutil
    try:
        shutil.rmtree(d, ignore_errors=True)
        _log("前回の更新の残りを消した %s" % d)
    except Exception as _e:
        _swallow(_e, "core/updater.py cleanup_leftovers")


# ── ダウンロードと照合 ───────────────────────────────────────────────
def parse_sums(text):
    """SHA256SUMS.txt → {ファイル名: sha256}。"""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[os.path.basename(m.group(2))] = m.group(1).lower()
    return out


class Cancelled(Exception):
    pass


def download(info, progress=None, cancelled=None, timeout=30):
    """Setup.exe を一時フォルダへ落として照合する。成功ならそのパス。失敗は例外。
    progress(済み, 全体) / cancelled() は任意。"""
    d = work_dir()
    os.makedirs(d, exist_ok=True)
    name = os.path.basename(info["setup_url"].split("?")[0])
    dst = os.path.join(d, name)
    expect = ""
    if info.get("sums_url"):
        with _get(info["sums_url"], timeout) as r:
            expect = parse_sums(r.read().decode("utf-8", "replace")).get(name, "")
    if not expect:
        raise RuntimeError(tr("SHA256SUMS に %s がありません", "%s is not listed in SHA256SUMS") % name)
    h = hashlib.sha256()
    part = dst + ".part"
    with _get(info["setup_url"], timeout) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancelled is not None and cancelled():
                raise Cancelled()
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)
    if h.hexdigest().lower() != expect:
        try:
            os.remove(part)
        except OSError:
            pass
        raise RuntimeError(tr("ダウンロードしたファイルが SHA256SUMS と一致しません",
                              "The downloaded file does not match SHA256SUMS"))
    os.replace(part, dst)
    _log("ダウンロード済み %s" % dst)
    return dst


# ── 入れ替え ────────────────────────────────────────────────────────
INSTALLER_ARGS = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/MFMRELAUNCH=1"]


def run_installer(setup):
    """Setup を «進み具合だけ出る・質問なし» で起動する（呼んだ側はこの後すぐ終了する）。

    起動中の Manager はインストーラが閉じてから入れ替え（installer.iss の PrepareToInstall）、
    /MFMRELAUNCH=1 なので入れ終わったら Manager を起動し直す（installer.iss の [Run]）。
    ダウンロードした Setup は、起動し直した Manager が消す（cleanup_leftovers）。
    PowerShell などの «窓の無い後始末役» は使わない（ウイルス対策ソフトに止められやすい）。"""
    import subprocess
    env = dict(os.environ)
    try:
        from core.maya_version import strip_frozen_env
        env = strip_frozen_env(env)
    except Exception as _e:
        _swallow(_e, "core/updater.py run_installer env")
    flags = 0
    for n in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
        flags |= getattr(subprocess, n, 0)
    _cl.popen([setup] + INSTALLER_ARGS, cwd=os.path.dirname(setup), env=env,
                     creationflags=flags, close_fds=True)
    _log("インストーラを起動 %s %s" % (setup, " ".join(INSTALLER_ARGS)))


# ── 定期の確認（UI から使う）──────────────────────────────────────────
def check_async(callback):
    """別スレッドで check_for_update し、結果（情報 or None）で callback を呼ぶ。
    callback は別スレッドから呼ばれるので、UI 側で UI スレッドへ渡すこと。"""
    def run():
        try:
            info = check_for_update()
        except Exception as e:
            _log("確認に失敗 %r" % (e,))
            info = None
        try:
            callback(info)
        except Exception as _e:
            _swallow(_e, "core/updater.py check_async callback")
    t = threading.Thread(target=run, name="mfm-update-check", daemon=True)
    t.start()
    return t
