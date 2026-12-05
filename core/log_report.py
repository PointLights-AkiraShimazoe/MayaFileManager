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
_PATH_BODY = r"(?:[^\s\"'<>|*?,;()\[\]{}]+|[ ](?=[^\\/\n\"'<>|=]{0,40}[\\/]))*"
_PATH_RE = re.compile(
    # ドライブ（直前が英数字でないこと。«try:\n» の «y:\» をドライブと見ないため）／UNC／
    # Perforce のデポ（//depot/...）／mac・Linux のホーム等。空白入りのフォルダ（Shared drives 等）も続ける
    r"(?:(?<![A-Za-z0-9_])[A-Za-z]:[\\/]|\\\\[^\\/\s\"'<>|]+[\\/]|(?<![:A-Za-z0-9_/])//(?=[A-Za-z0-9_])|"
    r"/(?:Users|home|mnt|Volumes|private|tmp|opt)/)" + _PATH_BODY)
# パスの付かないファイル名（tag='開く 名前.ma' 等）。素材・シーンの拡張子だけ
_BARE_EXT_RE = re.compile(
    r"\.{1,2}(ma|mb|fbx|obj|abc|usd|usda|usdc|usdz|blend|png|jpe?g|exr|tga|tiff?|psd|hdr|mov|mp4|wav|"
    r"uasset|umap|fx|hlsl)(?![A-Za-z0-9_])", re.IGNORECASE)
_NAME_STOP = set(" \t\r\n\"'<>|*?,;:()[]{}\\/")


def _bare_files(s):
    """パスの付かないファイル名 [(開始, 終了, 名前, 拡張子)]。拡張子から前へ辿る（どんな長さの行でも線形）。"""
    out = []
    last_end = 0
    for m in _BARE_EXT_RE.finditer(s):
        e = m.start()
        st = e
        while st > last_end and s[st - 1] not in _NAME_STOP:
            st -= 1
        if st == e or (st > 0 and s[st - 1] in "\\/"):
            continue
        out.append((st, m.end(), s[st:e].rstrip("."), m.group(1)))
        last_end = m.end()
    return out


_SPACED_ROOTS = (("Program Files (x86)", "ProgramFilesX86"), ("Program Files", "ProgramFiles"))
# Perforce のワークスペース名（ws=… ／ ws 名前 -> ／ client '…'）。案件名・PC 名が入る
_WS_RE = re.compile(r"(?i)(\bws\s*=\s*'?|\bws\s+|\bclient(?:s)?\s*[=:]?\s*'|\bworkspace\s*[=:]\s*'?)"
                    r"([^\s'\"\]\[(),]+)")


def _chunks(s, size=64 * 1024):
    """行の区切りで約 size 文字ずつに分ける（間で他のスレッドに譲る）。"""
    import time as _t
    if len(s) <= size:
        yield s
        return
    pos = 0
    while pos < len(s):
        end = s.find("\n", min(len(s), pos + size))
        end = len(s) if end < 0 else end + 1
        yield s[pos:end]
        pos = end
        _t.sleep(0)


def _trie_pattern(words):
    """語の一覧を、頭の共通部分でまとめた正規表現にする（数百語の «a|b|c…» は遅いため）。"""
    trie = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = True

    def build(node):
        end = "" in node
        alts = []
        for ch in sorted(k for k in node if k):
            alts.append(re.escape(ch) + build(node[ch]))
        if not alts:
            return ""
        body = alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
        return "(?:" + body + ")?" if end else body
    return build(trie)


def _mask_fragment(line):
    """時刻で始まらず、空白の無い 1 語だけで、英字と区切り（' \\ /）を含む行は名前の切れ端として伏せる。"""
    body = line.rstrip("\r\n")
    if not body or body[0] in "[ \t" or any(c.isspace() for c in body):
        return line
    if not any(c in "'\\/" for c in body) or not any(c.isalpha() for c in body):
        return line
    return "<fragment>" + line[len(body):]


class Masker:
    """フォルダ名・ファイル名を d1, d2… / f1.ext… に置き換える。

    実機 2026-12-05（伏せた zip にまだ案件名が残っていた）:
      * Perforce のワークスペース名（ws=…）に案件名・ユーザー名・PC 名が入る → ws1… に
      * 途中で行が割れたログではパスの頭（ドライブ）が無く、パスとして見つからない →
        zip 全体のパスから名前を先に集め（learn）、残った同じ名前もまとめて伏せる
      * «Program Files» の空白の後ろが伏せられていなかった
      * Windows のユーザー名・PC 名（環境変数）も伏せる"""

    MIN_NAME = 3
    # 名前の後追い（パスの外の断片）では伏せない、どこにでもある名前（パスの中では伏せる）
    GENERIC = frozenset("""
        maya python qt bin lib lib64 scripts script plug-ins plugins plugin prefs presets icons shelves
        users user documents desktop downloads appdata local roaming temp tmp programfiles programfilesx86
        windows system32 autodesk logs log file files manager core ui tools tool data images image
        settings setting assets asset scenes scene models model shaders shader textures texture sourceimages
        cache caches backup backups config configs site-packages packages package include share
        common default new old test tests main version versions build builds release releases
        open save import export reference references error errors warning info debug none true false
        maya_file_manager mayafilemanager usr opt home private volumes mnt var etc
        status path paths root roots name names dir dirs folder folders
    """.split())
    MIN_GLOBAL = 4      # 後追いで伏せる名前の最短の長さ（短い名前は普通の語と区別できない）

    def __init__(self):
        self.dirs = {}
        self.files = {}
        self.hosts = {}
        self.ws = {}
        self.ids = {}
        self._names_re = None
        for env, head in (("USERNAME", "user"), ("USER", "user"), ("COMPUTERNAME", "pc"),
                          ("P4USER", "user"), ("P4CLIENT", "ws")):
            v = (os.environ.get(env) or "").strip()
            if len(v) >= self.MIN_NAME and v.lower() not in self.ids:
                self.ids[v.lower()] = "%s%d" % (head, len([1 for t in self.ids.values() if t.startswith(head)]) + 1)

    def _tok(self, table, key, head):
        if key not in table:
            table[key] = "%s%d" % (head, len(table) + 1)
            self._names_re = None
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
        elif p.startswith("//"):
            head, rest = "//", p[2:]
        elif p.startswith("\\\\"):
            body = p[2:]
            m = re.search(r"[\\/]", body)
            host, rest = (body[:m.start()], body[m.start() + 1:]) if m else (body, "")
            head = "\\\\" + self._tok(self.hosts, host.lower(), "host") + "\\"
        else:
            head, rest = "/", p[1:]
        parts = re.split(r"([\\/])", rest)
        last = max([i for i in range(0, len(parts), 2) if parts[i]] or [-1])
        out = [self._name(x, i == last) if i % 2 == 0 else x for i, x in enumerate(parts)]
        return head + "".join(out)

    @staticmethod
    def _pre(s):
        for a, b in _SPACED_ROOTS:
            s = s.replace(a, b)
        return s

    def learn(self, s):
        """パスを見て名前を覚える（伏せる前に zip 全体で 1 回ずつ呼ぶ）。"""
        for part in _chunks(s):
            self._learn(part)

    def _learn(self, s):
        s = self._pre(s)
        for m in _PATH_RE.finditer(s):
            self.path(m.group(0))
        for m in _WS_RE.finditer(s):
            self._tok(self.ws, m.group(2).lower(), "ws")
        for _st, _en, name, ext in _bare_files(_PATH_RE.sub(" ", s)):
            self._tok(self.files, (name + "." + ext).lower(), "f")

    def _names_pattern(self):
        if self._names_re is None:
            def _keep(k):
                stem = k.rsplit(".", 1)[0] if k in self.files else k
                return (len(k) >= self.MIN_GLOBAL and k not in self.GENERIC and stem not in self.GENERIC
                        and not re.fullmatch(r"[\d._-]+", k))
            names = [k for k in list(self.dirs) + list(self.files) if _keep(k)]
            names += [k for k in list(self.ws) + list(self.ids) if len(k) >= self.MIN_NAME]
            names.sort(key=len, reverse=True)
            self._names_re = re.compile(
                r"(?i)(?<![A-Za-z0-9_])(" + _trie_pattern(names) + r")(?![A-Za-z0-9_])"
            ) if names else None
        return self._names_re

    def _token_of(self, name):
        k = name.lower()
        for table in (self.ws, self.ids, self.files, self.dirs):
            if k in table:
                return table[k] if table is not self.files else table[k] + (
                    "." + name.rsplit(".", 1)[1] if "." in name else "")
        return name

    def text(self, s):
        # 長いログは行の区切りで小分けにする（1 回の正規表現が長く GIL を握ると画面が描けなくなる。
        # 実機 2026-12-06: «ログを書き出しています» の窓が白いままだった）
        return "".join(self._text(part) for part in _chunks(s))

    def _text(self, s):
        s = self._pre(s)
        s = _WS_RE.sub(lambda m: m.group(1) + self._tok(self.ws, m.group(2).lower(), "ws"), s)
        s = _PATH_RE.sub(lambda m: self.path(m.group(0)), s)
        parts, pos = [], 0
        for st, en, name, ext in _bare_files(s):
            parts.append(s[pos:st])
            parts.append(self._tok(self.files, (name + "." + ext).lower(), "f") + "." + ext)
            pos = en
        parts.append(s[pos:])
        s = "".join(parts)
        pat = self._names_pattern()
        if pat is not None:
            s = pat.sub(lambda m: self._token_of(m.group(1)), s)
        # 行が割れて残った名前の切れ端（空白の無い 1 語だけの行で、時刻で始まらないもの）は丸ごと伏せる
        # （実機 2026-12-05: «K_CHR_…'» のような頭の欠けた名前が残っていた）
        return "".join(_mask_fragment(ln) for ln in s.splitlines(True))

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
    info = system_info() + ("Masked: yes (folder/file names hidden)\n" if mask else "Masked: no\n")
    datas = []
    for p, arc in files:
        try:
            datas.append((arc, _tail(p, per_file_max), None))
        except OSError as e:
            datas.append((arc, None, str(e)))
    if mk:
        # 先に zip 全体から名前を集める（行が割れたログの断片も伏せるため）
        mk.learn(info)
        for _arc, data, _err in datas:
            if data is not None:
                mk.learn(data.decode("utf-8", "surrogateescape"))
    tmp = dest + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("system_info.txt", mk.text(info) if mk else info)
        for arc, data, err in datas:
            if err is not None:
                z.writestr(arc + ".error.txt", mk.text(err) if mk else err)
            else:
                z.writestr(arc, mk.data(data) if mk else data)
    os.replace(tmp, dest)
    return dest


def default_name():
    return "MayaFileManager_logs_%s.zip" % time.strftime("%Y%m%d_%H%M")


def _body(zip_path, ja=True, masked=True):
    info = system_info()
    if masked:
        info = Masker().text(info)
    if ja:
        # 伏せずに送る同意は、書き出す前の画面で取る（ユーザー指示 2026-12-06: 本文にしれっと書いても
        # 許可を取ったことにならない）。本文には事実だけを書く
        note = ("（ログのフォルダ名・ファイル名は伏せてあります）" if masked else
                "（ログのフォルダ名・ファイル名は伏せていません。%s に同意して送ります）" % README_PRIVACY)
        return ("■ 何が起きたか\n\n\n■ どの操作で起きたか（手順）\n\n\n"
                "■ ログ\n%s を添付してください。\n%s\n\n■ 環境\n%s"
                % (os.path.basename(zip_path), note, info))
    note = ("(Folder and file names in the logs are hidden.)" if masked else
            "(Folder and file names are NOT hidden. Sent with consent to the README section "
            "\"Log reports and confidentiality\".)")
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
