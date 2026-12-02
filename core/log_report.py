# -*- coding: utf-8 -*-
"""ログを 1 つの zip に書き出して、作者へ報告する（r157、ユーザー指示 2026-12-02）。

  「直近ログの書き出し機能をヘルプメニューに追加し、ユーザーが私へログごと
    そのまま連絡出来るようにしておいてください。」
  「GitHub 等での受け取りが可能ならその経由の方が良いかもしれません。」

報告先は 2 つ。
  GitHub の Issue … 公開。zip をドラッグして添付する。誰でも読めるので、
                    ログに入っている PC 内のパス（フォルダ名・ファイル名）も公開になる
  メール           … 作者だけが読む。zip は自分で添付する（mailto では添付できない）
"""
import io
import os
import platform
import sys
import time
import zipfile
from urllib.parse import quote, urlencode

REPORT_EMAIL = "akira-shimazoe@pointlights.co.jp"
ISSUE_NEW_URL = "https://github.com/PointLights-AkiraShimazoe/MayaFileManager/issues/new"
DAYS = 3                      # 直近何日分のログを入れるか
PER_FILE_MAX = 3 * 1024 * 1024   # 1 ファイルあたりの上限（末尾を残す）


def app_dir():
    try:
        from ui.browser_util import _MFM_LOG_DIR as d
        return os.path.dirname(d)
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".maya_file_manager")


def system_info():
    try:
        from core.version import __version__
    except Exception:
        __version__ = "?"
    try:
        from core.compat import QtCore
        qt = getattr(QtCore, "__version__", "") or QtCore.qVersion()
    except Exception:
        qt = "?"
    return "\n".join([
        "Maya File Manager: %s" % __version__,
        "OS: %s" % platform.platform(),
        "Python: %s (%s)" % (platform.python_version(), sys.executable),
        "Qt: %s" % qt,
        "Created: %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
    ]) + "\n"


def _tail(path, limit):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > limit:
            f.seek(size - limit)
            data = f.read()
            nl = data.find(b"\n")
            data = (b"...(%d bytes omitted)...\n" % (size - limit)) + \
                (data[nl + 1:] if 0 <= nl < 4096 else data)
        else:
            data = f.read()
    return data


def collect(base=None, days=DAYS, now=None):
    """zip に入れるファイル [(絶対パス, zip 内の名前)]。"""
    base = base or app_dir()
    now = now or time.time()
    out = []
    logs = os.path.join(base, "logs")
    if os.path.isdir(logs):
        for n in sorted(os.listdir(logs)):
            p = os.path.join(logs, n)
            try:
                if os.path.isfile(p) and now - os.path.getmtime(p) <= days * 86400:
                    out.append((p, "logs/" + n))
            except OSError:
                pass
    for n in ("crash.log", "error.log"):
        p = os.path.join(base, n)
        if os.path.isfile(p):
            out.append((p, n))
    return out


def make_zip(dest, base=None, days=DAYS, per_file_max=PER_FILE_MAX):
    """dest に zip を作り、そのパスを返す。"""
    if not dest.lower().endswith(".zip"):
        dest += ".zip"
    files = collect(base, days)
    tmp = dest + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("system_info.txt", system_info())
        for p, arc in files:
            try:
                z.writestr(arc, _tail(p, per_file_max))
            except OSError as e:
                z.writestr(arc + ".error.txt", str(e))
    os.replace(tmp, dest)
    return dest


def default_name():
    return "MayaFileManager_logs_%s.zip" % time.strftime("%Y%m%d_%H%M")


def _body(zip_path, ja=True):
    info = system_info()
    if ja:
        return ("## 何が起きたか\n\n\n## どの操作で起きたか（手順）\n\n\n"
                "## ログ\n%s を添付してください。\n\n## 環境\n```\n%s```\n"
                % (os.path.basename(zip_path), info))
    return ("## What happened\n\n\n## Steps\n\n\n## Logs\nPlease attach %s.\n\n"
            "## Environment\n```\n%s```\n" % (os.path.basename(zip_path), info))


def issue_url(zip_path, ja=True):
    title = "[不具合] " if ja else "[Bug] "
    return ISSUE_NEW_URL + "?" + urlencode({"title": title, "body": _body(zip_path, ja)})


def mailto_url(zip_path, ja=True):
    subj = "Maya File Manager 不具合の報告" if ja else "Maya File Manager bug report"
    return "mailto:%s?subject=%s&body=%s" % (REPORT_EMAIL, quote(subj),
                                            quote(_body(zip_path, ja)))
