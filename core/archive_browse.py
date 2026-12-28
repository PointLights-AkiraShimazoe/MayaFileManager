# -*- coding: utf-8 -*-
"""圧縮ファイルの中身を «そのまま» ブラウズするための読み取り層（r97）。

できること／できないことは **Windows 標準のエクスプローラーと同じ** 方針:

  できる   : 中身の一覧表示・階層のたどり込み・中のファイルを開く
             （テンポラリへ展開してから既定アプリ／DCC へ）・展開（取り出し）
             ・中のファイルを外へ D&D（＝展開してから実ファイルを渡す）
  できない : 書庫の中身の書き換え（リネーム／削除／上書き保存）
             パスワード付き書庫の中身の展開（一覧は出る／エクスプローラー同様）

対応形式:
  .zip と tar 系（.tar/.tar.gz/.tgz/.tar.bz2/.tbz2/.tar.xz/.txz）… Python の標準で読む
  .rar / .7z / .tar.zst / .tzst / .cab … Windows 標準の tar.exe（Windows 11 の
      エクスプローラーと同じ libarchive）で読む（2026-12-12、ユーザー指示
      «.rar も Windows 標準になってるはずなので zip と同じ様に。rar 以外も Windows
      標準で対応可能なものは対応»）。tar.exe が無い環境（Windows 以外など）では対象外。
      tar.exe の一覧は Windows の文字コードで出るので、その文字コードで読む。表せない
      文字（«?» に化ける）を含む書庫は、丸ごとテンポラリへ展開して実ファイルから一覧を作る。
"""
import os
import hashlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from core import child_launch as _cl
from core.i18n import tr

# 拡張子（長いものから判定する。.tar.gz を .gz と誤判定しないため）
ZIP_EXTS = (".zip",)
TAR_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tbz2", ".txz", ".tar")
BSDTAR_EXTS = (".tar.zst", ".tzst", ".rar", ".7z", ".cab")
ALL_EXTS = ZIP_EXTS + TAR_EXTS + BSDTAR_EXTS

# 安全弁: 巨大書庫で UI が固まらないようにする
MAX_ENTRIES = 20000
MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024      # 1ファイル 2GB まで


class Entry(object):
    """書庫内の 1 エントリ（ディレクトリ含む）。name は «/» 区切りの相対パス。"""

    __slots__ = ("name", "is_dir", "size", "mtime", "encrypted")

    def __init__(self, name, is_dir=False, size=0, mtime=0.0, encrypted=False):
        self.name = name
        self.is_dir = is_dir
        self.size = size
        self.mtime = mtime
        self.encrypted = encrypted

    @property
    def base(self):
        return self.name.rstrip("/").rsplit("/", 1)[-1]


# ---------------------------------------------------------------------------
# Windows 標準の tar.exe（libarchive）
# ---------------------------------------------------------------------------
_bsdtar_cache = []


def bsdtar_path() -> str:
    """Windows 標準の tar.exe（無ければ ""）。"""
    if _bsdtar_cache:
        return _bsdtar_cache[0]
    p = ""
    if os.name == "nt":
        cand = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "tar.exe")
        if os.path.isfile(cand):
            p = cand
    _bsdtar_cache.append(p)
    return p


def _ansi_ok(s) -> bool:
    """tar.exe へ引数で渡せる文字だけか（Windows の ANSI コードページ）。
    tar.exe は引数を ANSI で受けるので、中国語の漢字や全角の «：» などが入った
    パスは «?» に化けて開けない（ユーザー報告 2026-12-13 の .rar）。"""
    if os.name != "nt" or not s:
        return True
    try:
        s.encode("mbcs", "strict")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def _run_tar(args, timeout=600):
    """書庫や展開先のパスが ANSI で表せない時は、書庫は標準入力から読ませ、
    展開先は作業フォルダにして渡す（どちらも Unicode のまま届く）。"""
    args = list(args)
    stdin, cwd = None, None
    if len(args) >= 2 and args[0] in ("-tvf", "-tf", "-xf") and not _ansi_ok(args[1]):
        stdin = open(args[1], "rb")
        args[1] = "-"
    if "-C" in args:
        i = args.index("-C")
        if i + 1 < len(args) and not _ansi_ok(args[i + 1]):
            cwd = args[i + 1]
            del args[i:i + 2]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)       # 配布版で黒い窓を出さない
    try:
        return _cl.run([bsdtar_path()] + args, capture_output=stdin is None, stdin=stdin,
                              stdout=subprocess.PIPE if stdin is not None else None,
                              stderr=subprocess.PIPE if stdin is not None else None,
                              cwd=cwd, timeout=timeout, creationflags=flags)
    finally:
        if stdin is not None:
            stdin.close()


def _tar_text(b) -> str:
    """tar.exe の出力（Windows の文字コード）を文字列に。"""
    enc = "mbcs" if os.name == "nt" else "utf-8"
    try:
        return (b or b"").decode(enc, "replace")
    except LookupError:
        return (b or b"").decode("utf-8", "replace")


def _tar_error(r) -> str:
    msg = _tar_text(r.stderr).strip().splitlines()
    msg = msg[-1] if msg else "tar.exe rc=%s" % r.returncode
    low = msg.lower()
    if "passphrase" in low or "encrypt" in low or "password" in low:
        return tr("パスワード付きの書庫は展開できません（%s）",
                  "Password-protected archives cannot be extracted (%s)") % msg
    return msg


# «-rw-r--r--  0 0  0   1000 12 12 23:05 名前» （日付は 3 語。年の時もある）
_LS_RE = re.compile(r"^([-dlcbpsStTrwx]{10})\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\S+\s+\S+\s(.*)$")
_FROM_CACHE = set()         # 一覧を «丸ごと展開した実ファイル» から作った書庫


def _bsdtar_all_dir(path) -> str:
    return os.path.join(_cache_root(path), "_all")


def _bsdtar_extract_all(path) -> str:
    """丸ごとテンポラリへ展開する（1 回だけ）。展開先を返す。"""
    root = _bsdtar_all_dir(path)
    mark = os.path.join(root, ".mfm_complete")
    if not os.path.isfile(mark):
        os.makedirs(root, exist_ok=True)
        r = _run_tar(["-xf", path, "-C", root])
        if r.returncode != 0:
            raise ValueError(_tar_error(r))
        open(mark, "w").close()
    return root


def _bsdtar_names(path):
    """-tv の形が読めない時の予備: 名前だけ（-tf）で一覧を作る。"""
    r = _run_tar(["-tf", path], timeout=180)
    out = []
    for raw in _tar_text(r.stdout).splitlines():
        name = _norm(raw)
        if not name or name.rstrip("/") in ("", "."):
            continue
        out.append(Entry(name=name, is_dir=raw.endswith("/")))
        if len(out) >= MAX_ENTRIES:
            break
    if not out and r.returncode != 0:
        raise ValueError(_tar_error(r))
    return out


_SHELL = set()              # tar.exe で名前を読めず、エクスプローラーの機能で読んだ書庫


def _shell_list(path):
    from core import win_shell_archive as _ws
    rows = _ws.list_archive(path, limit=MAX_ENTRIES)
    _SHELL.add(os.path.abspath(path))
    return [Entry(name=n, is_dir=d, size=sz) for n, d, sz in rows]


def _bsdtar_list(path):
    r = _run_tar(["-tvf", path], timeout=180)
    text = _tar_text(r.stdout)
    lines = [l for l in text.splitlines() if l.strip()]
    # r163: 中の名前が ANSI で表せないと tar.exe はその項目を飛ばす（«unreadable filename»）。
    # その時はエクスプローラーの機能（名前を Unicode のまま扱える）で読む
    if "unreadable filename" in _tar_text(r.stderr).lower():
        try:
            got = _shell_list(path)
            if got:
                return got
            _SHELL.discard(os.path.abspath(path))
            if r.returncode != 0 and not lines:
                raise ValueError(_tar_error(r))
        except ValueError:
            raise
        except Exception as e:
            if r.returncode != 0 and not lines:
                raise ValueError(tr("%s（%s）", "%s (%s)") % (_tar_error(r), e))
    _SHELL.discard(os.path.abspath(path))
    if r.returncode != 0 and not lines:
        raise ValueError(_tar_error(r))
    # tar.exe は «一部だけ読めない» 時も rc=1 を返す。読めた分は出す（r163）
    if lines and not any(_LS_RE.match(l) for l in lines):
        if any("?" in l or "\ufffd" in l for l in lines):
            lines = [lines[0] + " ?"]           # 下の «化ける名前» の道へ
        else:
            return _bsdtar_names(path)          # 形が違う出力 → 名前だけで
    entries = []
    lossy = False
    for line in lines:
        m = _LS_RE.match(line)
        if not m:
            if "?" in line or "\ufffd" in line:
                lossy = True
                break
            continue
        perm, size, raw = m.group(1), m.group(2), m.group(3)
        if "?" in raw or "\ufffd" in raw:
            lossy = True            # Windows の文字コードで表せない名前
            break
        name = _norm(raw)
        if not name or name.rstrip("/") in ("", "."):
            continue
        entries.append(Entry(name=name, is_dir=perm.startswith("d") or raw.endswith("/"),
                             size=int(size)))
        if len(entries) >= MAX_ENTRIES:
            break
    if not lossy:
        _FROM_CACHE.discard(os.path.abspath(path))
        return entries
    # 名前が化ける書庫: 丸ごと展開して実ファイルから一覧を作る（名前は正しく残る）
    root = _bsdtar_extract_all(path)
    _FROM_CACHE.add(os.path.abspath(path))
    entries = []
    for cur, dirs, files in os.walk(root):
        rel = os.path.relpath(cur, root)
        rel = "" if rel == "." else rel.replace(os.sep, "/") + "/"
        for d in dirs:
            entries.append(Entry(name=rel + d + "/", is_dir=True))
        for f in files:
            if not rel and f == ".mfm_complete":
                continue
            fp = os.path.join(cur, f)
            try:
                st = os.stat(fp)
                entries.append(Entry(name=rel + f, size=int(st.st_size), mtime=float(st.st_mtime)))
            except OSError:
                entries.append(Entry(name=rel + f))
        if len(entries) >= MAX_ENTRIES:
            break
    return entries


def _bsdtar_extract(path, wanted, dest):
    """wanted（書庫内パス。空なら全部）を dest へ。作ったファイルの実パスを返す。"""
    if os.path.abspath(path) in _SHELL:
        from core import win_shell_archive as _ws
        for w in (wanted or []):
            _safe_join(dest, w)
        try:
            _ws.extract(path, [w.rstrip("/") for w in (wanted or [])], dest)
        except Exception as e:
            raise ValueError(tr("展開できません: %s", "Cannot extract: %s") % e)
        made = []
        for w in (wanted or [""]):
            w = w.rstrip("/")
            p = _safe_join(dest, w) if w else os.path.normpath(dest)
            if os.path.isdir(p):
                for cur, _d, files in os.walk(p):
                    made.extend(os.path.join(cur, f) for f in files)
            elif os.path.isfile(p):
                made.append(p)
        return made
    if os.path.abspath(path) in _FROM_CACHE:
        src_root = _bsdtar_extract_all(path)
        made = []
        for w in (wanted or [""]):
            w = w.rstrip("/")
            src = _safe_join(src_root, w) if w else src_root
            if os.path.isdir(src):
                for cur, _d, files in os.walk(src):
                    for f in files:
                        if cur == src_root and f == ".mfm_complete":
                            continue
                        rel = os.path.relpath(os.path.join(cur, f), src_root)
                        dst = _safe_join(dest, rel.replace(os.sep, "/"))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        shutil.copy2(os.path.join(cur, f), dst)
                        made.append(dst)
            elif os.path.isfile(src):
                dst = _safe_join(dest, w)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                made.append(dst)
        return made
    for w in (wanted or []):
        _safe_join(dest, w)                       # 外に出る名前は拒否
    r = _run_tar(["-xf", path, "-C", dest] + [w.rstrip("/") for w in (wanted or [])])
    if r.returncode != 0:
        raise ValueError(_tar_error(r))
    made = []
    for w in (wanted or [""]):
        w = w.rstrip("/")
        p = _safe_join(dest, w) if w else os.path.normpath(dest)
        if os.path.isdir(p):
            for cur, _d, files in os.walk(p):
                made.extend(os.path.join(cur, f) for f in files)
        elif os.path.isfile(p):
            made.append(p)
    return made


def archive_kind(path) -> str:
    """"zip" / "tar" / "bsdtar" / "" （書庫でない）を返す。中身は見ずに拡張子で判定する。"""
    low = (path or "").lower()
    for e in BSDTAR_EXTS:
        if low.endswith(e):
            return "bsdtar" if bsdtar_path() else ""
    for e in TAR_EXTS:
        if low.endswith(e):
            return "tar"
    for e in ZIP_EXTS:
        if low.endswith(e):
            return "zip"
    return ""


def is_archive(path) -> bool:
    """ブラウズ対象の書庫ファイルか（実在するファイルであること）。"""
    try:
        return bool(archive_kind(path)) and os.path.isfile(path)
    except Exception:
        return False


def _norm(name) -> str:
    """書庫内パスを «/» 区切り・先頭 ./ 無し に正規化する。"""
    n = (name or "").replace("\\", "/")
    while n.startswith("./"):
        n = n[2:]
    return n.lstrip("/")


def list_entries(path):
    """書庫の中身を Entry のリストで返す（ディレクトリは実体が無くても補完する）。

    壊れた書庫・未対応形式は例外を送出せず ValueError を投げる（呼び出し側で表示）。
    """
    kind = archive_kind(path)
    entries = []
    try:
        if kind == "zip":
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist()[:MAX_ENTRIES]:
                    name = _norm(info.filename)
                    if not name:
                        continue
                    entries.append(Entry(
                        name=name,
                        is_dir=info.is_dir(),
                        size=int(info.file_size),
                        mtime=_zip_mtime(info),
                        # 0x1 = 暗号化フラグ（エクスプローラー同様、一覧は出せる）
                        encrypted=bool(info.flag_bits & 0x1)))
        elif kind == "tar":
            with tarfile.open(path) as tf:
                for m in tf.getmembers()[:MAX_ENTRIES]:
                    name = _norm(m.name)
                    if not name:
                        continue
                    entries.append(Entry(name=name, is_dir=m.isdir(),
                                         size=int(m.size), mtime=float(m.mtime)))
        elif kind == "bsdtar":
            entries = _bsdtar_list(path)
        else:
            raise ValueError(tr("未対応の形式です: %s", "Unsupported format: %s") % os.path.basename(path or ""))
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(tr("書庫を読めません: %s", "Cannot read the archive: %s") % (e,))
    return _with_implied_dirs(entries)


def _zip_mtime(info):
    try:
        import calendar
        return float(calendar.timegm(tuple(info.date_time) + (0, 0, -1)))
    except Exception:
        return 0.0


def _with_implied_dirs(entries):
    """"a/b/c.ma" しか無い書庫でも "a" と "a/b" を補って階層を作る。"""
    have = {e.name.rstrip("/") for e in entries}
    extra = []
    for e in list(entries):
        parts = e.name.rstrip("/").split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d and d not in have:
                have.add(d)
                extra.append(Entry(name=d + "/", is_dir=True))
    return entries + extra


def children(entries, inner_dir=""):
    """inner_dir（"" = 書庫ルート）の直下だけを返す。フォルダ先・名前順。"""
    base = _norm(inner_dir).rstrip("/")
    prefix = (base + "/") if base else ""
    out, seen = [], set()
    for e in entries:
        n = e.name.rstrip("/")
        if not n.startswith(prefix) or n == base:
            continue
        rest = n[len(prefix):]
        if not rest or "/" in rest:
            continue
        if rest in seen:
            continue
        seen.add(rest)
        out.append(e)
    out.sort(key=lambda x: (not x.is_dir, x.base.lower()))
    return out


def has_encrypted(entries) -> bool:
    return any(getattr(e, "encrypted", False) for e in entries)


# ---------------------------------------------------------------------------
# 取り出し（展開）
# ---------------------------------------------------------------------------

def _cache_root(archive_path) -> str:
    """書庫ごとのテンポラリ展開先。同じ書庫は同じ場所を使い回す。"""
    try:
        st = os.stat(archive_path)
        key = "%s|%s|%s" % (os.path.abspath(archive_path), st.st_size, int(st.st_mtime))
    except Exception:
        key = os.path.abspath(archive_path or "")
    h = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16]
    root = os.path.join(tempfile.gettempdir(), "mfm_archive", h)
    os.makedirs(root, exist_ok=True)
    return root


def _safe_join(dest, name) -> str:
    """Zip Slip 対策: 展開先の外に出るパスを拒否する。"""
    target = os.path.normpath(os.path.join(dest, *_norm(name).split("/")))
    root = os.path.normpath(dest)
    if os.path.normcase(target) != os.path.normcase(root) and \
            not os.path.normcase(target).startswith(os.path.normcase(root) + os.sep):
        raise ValueError(tr("書庫内に不正なパスが含まれています: %s", "The archive contains an unsafe path: %s") % name)
    return target


def extract_members(archive_path, names, dest):
    """names（書庫内パス）を dest へ展開し、作成された実パスのリストを返す。
    ディレクトリを指定した場合はその配下をまとめて展開する。"""
    kind = archive_kind(archive_path)
    wanted = [_norm(n) for n in (names or [])]
    made = []
    os.makedirs(dest, exist_ok=True)

    def _want(n):
        if not wanted:
            return True
        for w in wanted:
            ww = w.rstrip("/")
            if n == ww or n.startswith(ww + "/"):
                return True
        return False

    if kind == "zip":
        with zipfile.ZipFile(archive_path) as zf:
            for info in zf.infolist():
                n = _norm(info.filename).rstrip("/")
                if not n or not _want(n):
                    continue
                target = _safe_join(dest, n)
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                if info.file_size > MAX_EXTRACT_BYTES:
                    raise ValueError(tr("大きすぎて展開できません: %s", "Too large to extract: %s") % n)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(1024 * 256)
                        if not chunk:
                            break
                        dst.write(chunk)
                made.append(target)
    elif kind == "tar":
        with tarfile.open(archive_path) as tf:
            for m in tf.getmembers():
                n = _norm(m.name).rstrip("/")
                if not n or not _want(n):
                    continue
                target = _safe_join(dest, n)
                if m.isdir():
                    os.makedirs(target, exist_ok=True)
                    continue
                if not m.isfile():
                    continue        # シンボリックリンク等は展開しない（安全側）
                os.makedirs(os.path.dirname(target), exist_ok=True)
                src = tf.extractfile(m)
                if src is None:
                    continue
                with src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(1024 * 256)
                        if not chunk:
                            break
                        dst.write(chunk)
                made.append(target)
    elif kind == "bsdtar":
        made = _bsdtar_extract(archive_path, wanted, dest)
    else:
        raise ValueError(tr("未対応の形式です", "Unsupported format"))
    return made


def extract_to_temp(archive_path, names):
    """開く／D&D 用にテンポラリへ展開し、実パスのリストを返す。
    同じ書庫の同じファイルは 2 度展開しない（更新日時が変われば別扱い）。"""
    root = _cache_root(archive_path)
    todo, ready = [], []
    for n in (names or []):
        try:
            p = _safe_join(root, n)
        except ValueError:
            continue
        if os.path.isfile(p):
            ready.append(p)
        else:
            todo.append(n)
    if todo:
        ready.extend(extract_members(archive_path, todo, root))
    # 順序は要求順を保つ
    out, seen = [], set()
    for n in (names or []):
        try:
            p = _safe_join(root, n)
        except ValueError:
            continue
        k = os.path.normcase(p)
        if k in seen:
            continue
        seen.add(k)
        if os.path.exists(p):
            out.append(p)
    return out or ready
