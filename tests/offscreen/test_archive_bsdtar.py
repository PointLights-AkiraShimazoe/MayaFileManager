# -*- coding: utf-8 -*-
""".rar / .7z / .tar.zst / .tzst / .cab を zip と同じに扱う（ユーザー指示 2026-12-12
«.rar も Windows 標準になってるはずなので zip と同じ様に。rar 以外も Windows 標準で
  対応可能なものは対応»）。Windows 標準の tar.exe（libarchive）で読む。

A) どこでも（tar.exe を偽物に差し替え）: 一覧の読み取り・フォルダの判定・«./» の除去・
   1 つ／フォルダだけの展開・文字コードで表せない名前は丸ごと展開して実ファイルから一覧・
   パスワード付きの知らせ・tar.exe が無い環境では対象外
B) Windows で tar.exe がある時: 本物で .7z / .tar.zst（＋WinRAR があれば .rar）を作り、
   日本語・スペースの名前で一覧・展開・右クリックの解凍まで
"""
from _common import *  # noqa: F401,F403
from _common import finish
import os
import shutil
import subprocess
import tempfile

from core import archive_browse as ab

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


ENC = "mbcs" if os.name == "nt" else "utf-8"


class R(object):
    def __init__(self, rc=0, out="", err=""):
        self.returncode = rc
        self.stdout = out.encode(ENC, "replace") if isinstance(out, str) else out
        self.stderr = err.encode(ENC, "replace") if isinstance(err, str) else err


tmp = tempfile.mkdtemp(prefix="mfm_bsdtar_")
real_path = ab.bsdtar_path()
real_run = ab._run_tar

# ── A) 偽物の tar.exe ────────────────────────────────────────────────
LIST = ("drwxr-xr-x  0 0      0           0 12 12 23:05 scenes\r\n"
        "-rw-r--r--  0 0      0        1000 12 12 23:05 scenes/shot 010.ma\r\n"
        "-rw-r--r--  0 0      0          20 Dec 12  2025 ./readme.txt\r\n"
        "drwxrwxrwx  0 0      0           0 12 12 23:05 ./\r\n")
TREE = {"scenes/shot 010.ma": "m" * 1000, "readme.txt": "r" * 20}
calls = []


def fake_run(args, timeout=600, tree=TREE, listing=LIST):
    calls.append(list(args))
    if args[0] == "-tvf":
        return R(0, listing)
    if args[0] == "-xf":
        dest = args[3]
        names = [a.rstrip("/") for a in args[4:]]
        for n, body in tree.items():
            if names and not any(n == w or n.startswith(w + "/") for w in names):
                continue
            p = os.path.join(dest, *n.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", encoding="utf-8").write(body)
        return R(0)
    return R(1, err="bad")


ab._bsdtar_cache[:] = ["tar.exe"]
ab._run_tar = fake_run
try:
    a7 = os.path.join(tmp, "pack.7z")
    open(a7, "wb").write(b"7z")
    check(ab.archive_kind(a7) == "bsdtar" and ab.is_archive(a7), ".7z は tar.exe で扱う書庫")
    for ext in (".rar", ".tar.zst", ".tzst", ".cab", ".RAR"):
        check(ab.archive_kind("x" + ext) == "bsdtar", "%s も対象" % ext)
    check(ab.archive_kind("x.tar.gz") == "tar" and ab.archive_kind("x.zip") == "zip", "zip / tar 系は今まで通り")
    ents = ab.list_entries(a7)
    names = sorted(e.name for e in ents)
    check(names == ["readme.txt", "scenes", "scenes/shot 010.ma"], "一覧（«./» を除く・スペースの名前）（%r）" % names)
    sc = [e for e in ents if e.name == "scenes"][0]
    check(sc.is_dir and [e for e in ents if e.name == "scenes/shot 010.ma"][0].size == 1000,
          "フォルダの判定（末尾の / が無くても）とサイズ")
    kids = [e.base for e in ab.children(ents, "scenes")]
    check(kids == ["shot 010.ma"], "階層をたどれる（%r）" % kids)
    d1 = os.path.join(tmp, "out1")
    made = ab.extract_members(a7, ["scenes/shot 010.ma"], d1)
    check([os.path.relpath(p, d1) for p in made] == [os.path.join("scenes", "shot 010.ma")]
          and calls[-1][4:] == ["scenes/shot 010.ma"], "1 つだけ展開（%r）" % made)
    d2 = os.path.join(tmp, "out2")
    made = ab.extract_members(a7, ["scenes/"], d2)
    check(len(made) == 1 and made[0].endswith("shot 010.ma"), "フォルダごと展開")
    d3 = os.path.join(tmp, "out3")
    made = ab.extract_members(a7, None, d3)
    check(len(made) == 2 and calls[-1][4:] == [], "全部を展開（右クリックの解凍）")
    try:
        ab.extract_members(a7, ["../evil.txt"], os.path.join(tmp, "out4"))
        check(False, "外へ出る名前は拒否")
    except ValueError:
        check(True, "外へ出る名前は拒否")

    # 文字コードで表せない名前（? に化ける）→ 丸ごと展開して実ファイルから
    TREE2 = {"漢\u2603字/a.ma": "x", "b.txt": "yy"}
    LIST2 = "-rw-r--r--  0 0  0  1 12 12 23:05 ?/a.ma\r\n-rw-r--r--  0 0  0  2 12 12 23:05 b.txt\r\n"
    ab._run_tar = lambda args, timeout=600: fake_run(args, timeout, TREE2, LIST2)
    a8 = os.path.join(tmp, "uni.rar")
    open(a8, "wb").write(b"Rar!")
    ents = ab.list_entries(a8)
    names = sorted(e.name for e in ents)
    check("漢\u2603字/a.ma" in names and "b.txt" in names and ".mfm_complete" not in names,
          "化ける名前の書庫は実ファイルから一覧（名前が正しい）（%r）" % names)
    d5 = os.path.join(tmp, "out5")
    made = ab.extract_members(a8, ["漢\u2603字/a.ma"], d5)
    check(len(made) == 1 and os.path.isfile(made[0]) and "\u2603" in made[0], "化ける名前も展開できる")

    # r163: 一部だけ読めない（rc=1）でも読めた分は出す／形の違う -tv 出力は名前だけで
    ab._run_tar = lambda args, timeout=600: R(1, LIST, "tar.exe: some warning") if args[0] == "-tvf" else R(1)
    a9 = os.path.join(tmp, "warn.rar"); open(a9, "wb").write(b"Rar!")
    check(len(ab.list_entries(a9)) == 3, "rc=1 でも読めた一覧は出す")
    ODD = "x 1 2 3 scenes/shot.ma\r\nx 1 2 3 readme.txt\r\n"
    ab._run_tar = lambda args, timeout=600: (R(0, ODD) if args[0] == "-tvf" else R(0, "scenes/\r\nscenes/shot.ma\r\nreadme.txt\r\n"))
    a10 = os.path.join(tmp, "odd.rar"); open(a10, "wb").write(b"Rar!")
    nm = sorted(e.name for e in ab.list_entries(a10))
    check("scenes/shot.ma" in nm and "readme.txt" in nm, "-tv の形が違う時は名前だけで一覧（%r）" % nm)
    ab._run_tar = lambda args, timeout=600: R(1, err="tar.exe: Passphrase required for this entry")
    try:
        got = ab.list_entries(a7)
        check(False, "パスワード付きを知らせる（例外なし: %r）" % (got,))
    except ValueError as e:
        check("パスワード" in str(e), "パスワード付きを知らせる（%s）" % e)
    ab._bsdtar_cache[:] = [""]
    check(ab.archive_kind(a7) == "" and not ab.is_archive(a7), "tar.exe が無い環境では普通のファイル扱い")
finally:
    ab._run_tar = real_run
    ab._bsdtar_cache[:] = [real_path]

# ── B) 本物（Windows） ───────────────────────────────────────────────
if os.name == "nt" and ab.bsdtar_path():
    src = os.path.join(tmp, "src")
    os.makedirs(os.path.join(src, "サブ フォルダ"))
    open(os.path.join(src, "日本語の名前.ma"), "w").write("x" * 1000)
    open(os.path.join(src, "サブ フォルダ", "a b.txt"), "w").write("y")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    made_archives = []
    for ext in (".7z", ".tar.zst"):
        a = os.path.join(tmp, "real" + ext)
        subprocess.run([ab.bsdtar_path(), "-a", "-cf", a, "-C", src, "."], capture_output=True, creationflags=flags)
        if os.path.isfile(a):
            made_archives.append(a)
    for rarexe in (r"C:\Program Files\WinRAR\Rar.exe", r"C:\Program Files (x86)\WinRAR\Rar.exe"):
        if os.path.isfile(rarexe):
            a = os.path.join(tmp, "real.rar")
            subprocess.run([rarexe, "a", "-r", "-ep1", a, src + "\\*"], capture_output=True, creationflags=flags)
            if os.path.isfile(a):
                made_archives.append(a)
            break
    check(len(made_archives) >= 2, "本物の書庫を作れた（%r）" % [os.path.basename(a) for a in made_archives])
    for a in made_archives:
        ext = a[len(os.path.join(tmp, "real")):]
        ents = ab.list_entries(a)
        names = sorted(e.name.rstrip("/") for e in ents)
        check("日本語の名前.ma" in names and "サブ フォルダ/a b.txt" in names, "%s: 一覧（%r）" % (ext, names))
        d = os.path.join(tmp, "x" + ext.replace(".", "_"))
        made = ab.extract_members(a, ["サブ フォルダ/"], d)
        check(len(made) == 1 and made[0].endswith("a b.txt"), "%s: フォルダだけ展開" % ext)
        tmpf = ab.extract_to_temp(a, ["日本語の名前.ma"])
        check(len(tmpf) == 1 and os.path.getsize(tmpf[0]) == 1000, "%s: 開く用にテンポラリへ" % ext)
    # r163: 書庫の名前・展開先に ANSI で表せない字（中国語の漢字・全角の «：»）
    wide = os.path.join(tmp, "宽 威玛西娜_线：追放")
    os.makedirs(wide, exist_ok=True)
    for a in list(made_archives):
        ext = a[len(os.path.join(tmp, "real")):]
        w = os.path.join(wide, "_威玛西娜原皮_by_线：追放" + ext)
        shutil.copy2(a, w)
        try:
            names = sorted(e.name.rstrip("/") for e in ab.list_entries(w))
            ok = "日本語の名前.ma" in names
        except Exception as e:
            ok, names = False, str(e)
        check(ok, "%s: 名前に中国語・全角コロンがある書庫も一覧（%r）" % (ext, names))
        d = os.path.join(wide, "出力" + ext.replace(".", "_"))
        try:
            made = ab.extract_members(w, ["サブ フォルダ/"], d)
        except Exception as e:
            made = [str(e)]
        check(len(made) == 1 and str(made[0]).endswith("a b.txt"), "%s: そこから展開もできる（%r）" % (ext, made))
    # r163: 中の名前に ANSI で表せない字（«桦» など）がある rar／7z → エクスプローラーの機能で
    src2 = os.path.join(tmp, "src2"); os.makedirs(os.path.join(src2, "秋桦 原皮"))
    open(os.path.join(src2, "秋桦 原皮", "秋桦.pmx"), "w").write("z" * 300)
    open(os.path.join(src2, "readme.txt"), "w").write("r")
    for rarexe in (r"C:\Program Files\WinRAR\Rar.exe", r"C:\Program Files (x86)\WinRAR\Rar.exe"):
        if os.path.isfile(rarexe):
            a = os.path.join(wide, "_秋桦原皮_by_线：追放.rar")
            subprocess.run([rarexe, "a", "-r", "-ep1", "-idq", a, src2 + "\\*"], capture_output=True, creationflags=flags)
            try:
                nm = sorted(e.name.rstrip("/") for e in ab.list_entries(a))
            except Exception as e:
                nm = [repr(e)]
            check("秋桦 原皮/秋桦.pmx" in nm and "readme.txt" in nm, "中の名前が ANSI で表せない rar も一覧（%r）" % nm)
            d = os.path.join(wide, "出力_秋桦")
            try:
                made = ab.extract_members(a, ["秋桦 原皮/秋桦.pmx"], d)
            except Exception as e:
                made = [repr(e)]
            check(len(made) == 1 and os.path.isfile(str(made[0])) and os.path.getsize(made[0]) == 300,
                  "そのファイルを展開できる（%r）" % made)
            tmpf = ab.extract_to_temp(a, ["秋桦 原皮/秋桦.pmx"])
            check(len(tmpf) == 1 and os.path.isfile(tmpf[0]), "開く用にテンポラリへ（%r）" % tmpf)
            break
    # 右クリックの «ここに解凍»
    from ui import archive_column as acol
    a = made_archives[0]
    ok = acol.extract_archive(None, a, True)
    here = os.path.join(tmp, "real")
    check(ok and os.path.isfile(os.path.join(here, "日本語の名前.ma")), "右クリックの «ここに解凍»")
shutil.rmtree(tmp, ignore_errors=True)
finish(not fails)
