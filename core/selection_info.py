"""最下部の情報（2026-12-17 ユーザー指示）。最後にクリックしたエリアの選択から作る。

* 1 件のファイル: サイズ・更新日時・更新者（Perforce なら最後に登録した人、それ以外は所有者）
  ＋ 作成日時・読み取り専用・画像の大きさ・Maya の版
* 1 件のフォルダ: 配下のファイル数・フォルダ数・合計サイズ・最新の更新日時（とそのファイル）
* 複数: 選択数（ファイル・フォルダ）・合計サイズ・平均サイズ・更新日時の幅
重い処理（フォルダの集計・Perforce への問い合わせ）は呼び出し側が別スレッドで回す。
フォルダの集計は時間と件数に上限を付け、打ち切った時は «以上» と出す。"""
import os
import stat as _stat
import time

from core.i18n import tr

WALK_BUDGET_SEC = 2.0
WALK_MAX_ENTRIES = 200000


def human_size(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024.0
    return "%d B" % n


def _dt(t):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    except Exception:
        return ""


def owner_of(path):
    """ファイルの所有者（Windows はアカウント名、その他はユーザー名）。分からなければ ""。"""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            adv = ctypes.windll.advapi32
            OWNER = 1
            psid = ctypes.c_void_p()
            psd = ctypes.c_void_p()
            rc = adv.GetNamedSecurityInfoW(ctypes.c_wchar_p(path), 1, OWNER, ctypes.byref(psid),
                                           None, None, None, ctypes.byref(psd))
            if rc != 0:
                return ""
            try:
                name = ctypes.create_unicode_buffer(256)
                dom = ctypes.create_unicode_buffer(256)
                n1, n2 = wintypes.DWORD(256), wintypes.DWORD(256)
                use = wintypes.DWORD()
                if adv.LookupAccountSidW(None, psid, name, ctypes.byref(n1), dom, ctypes.byref(n2), ctypes.byref(use)):
                    return name.value
            finally:
                ctypes.windll.kernel32.LocalFree(psd)
        except Exception:
            return ""
        return ""
    try:
        import pwd
        return pwd.getpwuid(os.stat(path).st_uid).pw_name
    except Exception:
        return ""


def _image_size(path):
    try:
        from core.compat import QImageReader
    except Exception:
        try:
            from PySide6.QtGui import QImageReader
        except Exception:
            return None
    try:
        r = QImageReader(path)
        s = r.size()
        return (s.width(), s.height()) if s.isValid() and s.width() > 0 else None
    except Exception:
        return None


def _maya_version(path):
    low = path.lower()
    try:
        if low.endswith(".ma"):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for _ in range(20):
                    ln = f.readline()
                    if ln.startswith("//Maya ASCII"):
                        return ln.split()[2] if len(ln.split()) > 2 else ""
                    if ln.startswith("requires maya"):
                        return ln.split('"')[1]
    except Exception:
        return ""
    return ""


IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".tga", ".exr", ".gif", ".webp")


def summarize(paths, p4_user=None, budget=WALK_BUDGET_SEC):
    """情報の辞書を返す。p4_user(path) -> (user, time) か None（Perforce の最後の登録者）。"""
    paths = [p for p in (paths or []) if p]
    if not paths:
        return {"kind": "none"}
    if len(paths) == 1:
        p = paths[0]
        try:
            st = os.stat(p)
        except OSError:
            return {"kind": "missing", "path": p}
        if _stat.S_ISDIR(st.st_mode):
            return dict(_walk(p, budget), kind="dir", path=p, owner=owner_of(p))
        d = {"kind": "file", "path": p, "size": st.st_size, "mtime": st.st_mtime,
             "ctime": getattr(st, "st_birthtime", st.st_ctime) if os.name != "nt" else st.st_ctime,
             "readonly": not os.access(p, os.W_OK), "owner": owner_of(p)}
        if p4_user:
            try:
                got = p4_user(p)
            except Exception:
                got = None
            if got:
                d["p4_user"], d["p4_time"] = got
        low = p.lower()
        if low.endswith(IMAGE_EXTS):
            d["image"] = _image_size(p)
        if low.endswith(".ma"):
            d["maya"] = _maya_version(p)
        return d
    files, dirs, total, sizes, tmin, tmax = 0, 0, 0, [], None, None
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if _stat.S_ISDIR(st.st_mode):
            dirs += 1
        else:
            files += 1
            total += st.st_size
            sizes.append(st.st_size)
        tmin = st.st_mtime if tmin is None else min(tmin, st.st_mtime)
        tmax = st.st_mtime if tmax is None else max(tmax, st.st_mtime)
    return {"kind": "multi", "count": len(paths), "files": files, "dirs": dirs, "total": total,
            "avg": (total / len(sizes)) if sizes else 0, "tmin": tmin, "tmax": tmax}


def _walk(root, budget):
    t0 = time.monotonic()
    files = dirs = total = 0
    newest, newest_name = None, ""
    partial = False
    stack = [root]
    n = 0
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                n += 1
                if n > WALK_MAX_ENTRIES or (n % 500 == 0 and time.monotonic() - t0 > budget):
                    partial = True
                    stack = []
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        dirs += 1
                        stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                files += 1
                total += st.st_size
                if newest is None or st.st_mtime > newest:
                    newest, newest_name = st.st_mtime, e.name
    return {"files": files, "dirs": dirs, "total": total, "newest": newest, "newest_name": newest_name,
            "partial": partial}


def format_line(d):
    """(最下部の 1 行, ツールチップ)。項目名は単語だけ（UI 方針）。"""
    k = d.get("kind")
    if k in (None, "none"):
        return "", ""
    if k == "missing":
        return tr("見つからない", "Not found"), d.get("path", "")
    sep = "  ·  "
    if k == "file":
        parts = [tr("サイズ %s", "Size %s") % human_size(d["size"]),
                 tr("更新 %s", "Modified %s") % _dt(d["mtime"])]
        who = d.get("p4_user") or d.get("owner")
        if who:
            parts.append(tr("更新者 %s", "By %s") % who)
        if d.get("image"):
            parts.append("%d×%d" % d["image"])
        if d.get("maya"):
            parts.append("Maya %s" % d["maya"])
        if d.get("readonly"):
            parts.append(tr("読み取り専用", "Read-only"))
        tip = "\n".join(filter(None, [
            d.get("path", ""),
            tr("作成 %s", "Created %s") % _dt(d.get("ctime")),
            (tr("Perforce の最後の登録: %s（%s）", "Last Perforce submit: %s (%s)")
             % (d["p4_user"], _dt(d.get("p4_time")))) if d.get("p4_user") else "",
            (tr("所有者 %s", "Owner %s") % d["owner"]) if d.get("owner") else "",
            "%d bytes" % d["size"]]))
        return sep.join(parts), tip
    if k == "dir":
        more = tr("以上", "+") if d.get("partial") else ""
        parts = [tr("ファイル %d%s", "Files %d%s") % (d["files"], more),
                 tr("フォルダ %d%s", "Folders %d%s") % (d["dirs"], more),
                 tr("合計 %s%s", "Total %s%s") % (human_size(d["total"]), more)]
        if d.get("newest"):
            parts.append(tr("最新 %s", "Latest %s") % _dt(d["newest"]))
        tip = "\n".join(filter(None, [
            d.get("path", ""),
            (tr("最後に更新: %s", "Last updated: %s") % d["newest_name"]) if d.get("newest_name") else "",
            (tr("所有者 %s", "Owner %s") % d["owner"]) if d.get("owner") else "",
            tr("（時間がかかるため途中まで数えた）", "(counted partially; it took too long)") if d.get("partial") else ""]))
        return sep.join(parts), tip
    parts = [tr("選択 %d（ファイル %d・フォルダ %d）", "Selected %d (files %d, folders %d)")
             % (d["count"], d["files"], d["dirs"]),
             tr("合計 %s", "Total %s") % human_size(d["total"])]
    if d["files"]:
        parts.append(tr("平均 %s", "Average %s") % human_size(d["avg"]))
    if d.get("tmin") and d.get("tmax"):
        parts.append(tr("更新 %s 〜 %s", "Modified %s – %s") % (_dt(d["tmin"]), _dt(d["tmax"])))
    return sep.join(parts), ""
