# -*- coding: utf-8 -*-
"""ログを 1 つの zip に書き出して、作者へ報告する（r157、ユーザー指示 2026-12-02）。

報告先はメールだけ（作者だけが読む。zip は自分で添付する。mailto では添付できない）。
ユーザー指示 2026-12-04:
  * GitHub は内容が公開されて危険なので無し
  * フォルダ名・ファイル名を伏せた zip を既定にする（伏せない方が原因の特定の精度は
    上がる。伏せずに送る時は README の «ログの報告と秘密保持» に同意した上で送る）
  * メール本文に、ログにフォルダ名・ファイル名が入ること（＝作者が見ることの許可）を書く
"""
import io
import os
import platform
import re
import sys
import time
import zipfile
from urllib.parse import quote

REPORT_EMAIL = "akira-shimazoe@pointlights.co.jp"
README_PRIVACY = "README «ログの報告と秘密保持»"
DAYS = 3                      # 直近何日分のログを入れるか
PER_FILE_MAX = 3 * 1024 * 1024   # 1 ファイルあたりの上限（末尾を残す）


def app_dir():
    try:
        from ui.browser_util import _MFM_LOG_DIR as d
        return os.path.dirname(d)
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".maya_file_manager")


# ── フォルダ名・ファイル名を伏せる ─────────────────────────────────
# Windows のドライブ（C:\ / C:/）、UNC（\\server\share）、mac/Linux のホーム等で始まる
# パスを見つけ、各段の名前を記号に置き換える。同じ名前は zip の中でいつも同じ記号。
# ドライブ文字と拡張子は残す（どの種類のファイルで起きたかは追えるように）。
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\[^\\/\s\"'<>|]+[\\/]|/(?:Users|home|mnt|Volumes|private|tmp|opt)/)"
    r"[^\s\"'<>|*?,;()\[\]{}]*")


class Masker:
    """パスの中のフォルダ名・ファイル名を d1, d2… / f1.ext… に置き換える。"""

    def __init__(self):
        self.dirs = {}
        self.files = {}
        self.hosts = {}

    def _tok(self, table, key, head):
        if key not in table:
            table[key] = "%s%d" % (head, len(table) + 1)
        return table[key]

    def _name(self, comp, last):
        if not comp:
            return comp
        m = re.match(r"^(.*?)([.:]*)$", comp)
        body, tail = m.group(1), m.group(2)
        if not body:
            return comp
        if last and "." in body.strip("."):
            stem, ext = body.rsplit(".", 1)
            return self._tok(self.files, body.lower(), "f") + "." + ext + tail
        return self._tok(self.dirs, body.lower(), "d") + tail

    def path(self, p):
        if re.match(r"^[A-Za-z]:[\\/]", p):
            head, rest = p[:3], p[3:]
        elif p.startswith("\\\\"):
            host, _sep, rest = p[2:].partition(p[2:][len(re.split(r"[\\/]", p[2:])[0])] if re.search(r"[\\/]", p[2:]) else "\\")
            head = "\\\\" + self._tok(self.hosts, host.lower(), "host") + "\\"
        else:
            head, rest = "/", p[1:]
        parts = re.split(r"([\\/])", rest)
        names = [i for i in range(0, len(parts), 2)]
        last = max([i for i in names if parts[i]] or [-1])
        out = [self._name(x, i == last) if i % 2 == 0 else x for i, x in enumerate(parts)]
        return head + "".join(out)

    def text(self, s):
        return _PATH_RE.sub(lambda m: self.path(m.group(0)), s)

    def data(self, b):
        return self.text(b.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")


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


def make_zip(dest, base=None, days=DAYS, per_file_max=PER_FILE_MAX, mask=True):
    """dest に zip を作り、そのパスを返す。mask=True（既定）ならフォルダ名・ファイル名を伏せる。"""
    if not dest.lower().endswith(".zip"):
        dest += ".zip"
    files = collect(base, days)
    mk = Masker() if mask else None
    tmp = dest + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        info = system_info() + ("Masked: yes (folder/file names hidden)\n" if mask else "Masked: no\n")
        z.writestr("system_info.txt", mk.text(info) if mk else info)
        for p, arc in files:
            try:
                data = _tail(p, per_file_max)
                z.writestr(arc, mk.data(data) if mk else data)
            except OSError as e:
                z.writestr(arc + ".error.txt", str(e))
    os.replace(tmp, dest)
    return dest


def default_name():
    return "MayaFileManager_logs_%s.zip" % time.strftime("%Y%m%d_%H%M")


def _body(zip_path, ja=True, masked=True):
    info = system_info()
    if masked:
        info = Masker().text(info)
    if ja:
        note = ("（ログのフォルダ名・ファイル名は伏せてあります）" if masked else
                "このログにはフォルダ名・ファイル名が含まれます。このメールを送ることで、作者が"
                "それを見ることを許可し、%s に同意したものとします。" % README_PRIVACY)
        return ("■ 何が起きたか\n\n\n■ どの操作で起きたか（手順）\n\n\n"
                "■ ログ\n%s を添付してください。\n%s\n\n■ 環境\n%s"
                % (os.path.basename(zip_path), note, info))
    note = ("(Folder and file names in the logs are hidden.)" if masked else
            "These logs contain folder and file names. By sending this mail you allow the author "
            "to read them and agree to the README section \"Log reports and confidentiality\".")
    return ("- What happened\n\n\n- Steps\n\n\n- Logs\nPlease attach %s.\n%s\n\n"
            "- Environment\n%s" % (os.path.basename(zip_path), note, info))


def mail_subject(ja=True):
    return "Maya File Manager 不具合の報告" if ja else "Maya File Manager bug report"


def mailto_url(zip_path, ja=True, masked=True):
    return "mailto:%s?subject=%s&body=%s" % (REPORT_EMAIL, quote(mail_subject(ja)),
                                            quote(_body(zip_path, ja, masked)))


def mail_text(zip_path, ja=True, masked=True):
    """メールアプリが開けなかった時にクリップボードへ入れる文。"""
    return "%s %s\n%s %s\n\n%s" % ("宛先:" if ja else "To:", REPORT_EMAIL,
                                    "件名:" if ja else "Subject:", mail_subject(ja),
                                    _body(zip_path, ja, masked))
