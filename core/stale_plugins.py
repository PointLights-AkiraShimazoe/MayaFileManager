# -*- coding: utf-8 -*-
"""シーンに残っている «この PC に無いプラグイン» の記述を見つけて消す（r158）。

ユーザー指示 2026-12-02:
  「不明なプラグインが存在している場合、これらのエラーが出るコマンドの最初で
    一覧を出し、そのシーンファイルからそもそも削除するかを選択させてください。」
  「コマンド実行の度にサーチが走って挙動が重くなることは望んでません。」
  「参照先に含まれている場合は、結局でますが、それはスルーします。どのファイルに
    入っているかの調査が体感の待ち時間無しで出来る場合は、どのファイル由来かも
    フルパスで出してください。」

仕組み
  * Maya は、シーンの «requires "プラグイン名" "版";» に書かれたプラグインを、PC に
    入っていればオートロードの設定に関係なく読み込む。入っていない時だけ
    «Plug-in, "…", was not found on MAYA_PLUG_IN_PATH.» のエラーになる。
  * 消せるのはテキストの .ma だけ（.mb はバイナリなので開く前には触らない）。
  * 読むのはファイルの先頭（最初の createNode まで）だけ。数百 MB のシーンでも一瞬。
  * この PC で使えるプラグインの一覧は Maya ごとに 1 回だけ聞いて覚える（Manager 側）。
  * 参照先（file -r で読み込むファイル）は、先頭だけを短い時間の上限つきで読んで、
    同じ «無いプラグイン» が書かれているかを調べる（.mb は先頭の文字列を探すだけ）。
"""
import os
import re
import time

HEADER_MAX_LINES = 20000          # 先頭を読む上限（requires はふつう 100 行以内）
_Q = re.compile(r'"((?:[^"\\]|\\.)*)"')
BUILTIN = {"maya"}                # requires maya "2027"; は対象外

# Maya に送って «この PC で使えるプラグイン名» を返させる式（1 回だけ）
AVAIL_TAG = "MFMPLUGS:"
AVAIL_CODE = r'''(lambda: (lambda os, json, mel, cmds: "MFMPLUGS:" + json.dumps(sorted(set(
    [os.path.splitext(f)[0].lower()
     for d in (mel.eval("getenv MAYA_PLUG_IN_PATH") or "").split(os.pathsep) if d and os.path.isdir(d)
     for f in os.listdir(d)
     if os.path.splitext(f)[1].lower() in (".mll", ".so", ".bundle", ".py", ".pyc", ".dll")]
    + [p.lower() for p in (cmds.pluginInfo(q=True, listPlugins=True) or [])]))))(
    __import__("os"), __import__("json"), __import__("maya.mel", fromlist=["mel"]),
    __import__("maya.cmds", fromlist=["cmds"])))()'''
# commandPort は «1 行 = 1 つの命令» で受け取る。改行が入ると Maya が実行できず、
# 一覧が取れないまま点検が飛ばされていた（実機 2026-12-02）。必ず 1 行にして送る。
AVAIL_CODE = " ".join(ln.strip() for ln in AVAIL_CODE.splitlines())


_PLUG_EXTS = (".nll.dll", ".mll", ".py", ".pyc", ".so", ".bundle", ".dll", ".lib")


def plugin_key(name):
    """プラグイン名の比べ方: 小文字で、拡張子（.py / .mll / .so / .bundle 等）を外す。
    requires には «renderSetup.py» のように拡張子付きで書かれるものがあり、使えるプラグインの
    一覧（ファイル名から拡張子を外したもの）と合わずに «無い» と誤って出ていた（実機 2026-12-05）。"""
    k = str(name or "").strip().lower()
    for ext in _PLUG_EXTS:
        if k.endswith(ext) and len(k) > len(ext):
            return k[:-len(ext)]
    return k


def parse_avail(reply):
    import json
    s = str(reply or "")
    i = s.find(AVAIL_TAG)
    if i < 0:
        return None
    try:
        return set(json.loads(s[i + len(AVAIL_TAG):].strip()))
    except Exception:
        return None


def _statements(lines):
    """先頭の行から «文»（; で終わるまで）を取り出す: [(開始行, 終了行, 本文)]。"""
    out, start, buf = [], None, []
    for i, ln in enumerate(lines):
        if start is None:
            if ln.startswith(("requires ", "file ")):
                start, buf = i, [ln]
            else:
                continue
        else:
            buf.append(ln)
        if ln.rstrip().endswith(";"):
            out.append((start, i, "".join(buf)))
            start, buf = None, []
    return out


def read_header(path, max_lines=HEADER_MAX_LINES):
    """.ma の先頭（最初の createNode の手前まで）の行を返す（改行つき・原文のまま）。"""
    lines = []
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        for ln in f:
            if ln.startswith("createNode ") or len(lines) >= max_lines:
                break
            lines.append(ln)
    return lines


def requires_of(lines):
    """[(プラグイン名, 開始行, 終了行)]"""
    out = []
    for s, e, text in _statements(lines):
        if not text.startswith("requires "):
            continue
        # requires [-nodeType "型" ...] "プラグイン名" "版";  ／ requires maya "2027";
        q = _Q.findall(text)
        if len(q) < 2 or re.match(r"requires\s+maya\b", text):
            continue
        name = q[-2]
        if name.lower() not in BUILTIN:
            out.append((name, s, e))
    return out


_NS = re.compile(r'-ns\s+"((?:[^"\\]|\\.)*)"')


def references_with_ns(lines, scene_path=""):
    """[(参照先のフルパス, [namespace, ...])]（ファイルごとに 1 つ・順番どおり）。"""
    order, ns = [], {}
    for p, n in _refs_raw(lines, scene_path):
        k = os.path.normcase(p)
        if k not in ns:
            ns[k] = []
            order.append(p)
        if n and n not in ns[k]:
            ns[k].append(n)
    return [(p, ns[os.path.normcase(p)]) for p in order]


def references_of(lines, scene_path=""):
    """file -r / -rdi で読み込むファイルのフルパス（重複なし・順番どおり）。"""
    return [p for p, _n in references_with_ns(lines, scene_path)]


def _refs_raw(lines, scene_path=""):
    out = []
    base = os.path.dirname(scene_path)
    for _s, _e, text in _statements(lines):
        if not text.startswith("file ") or (" -r " not in text and " -rdi " not in text):
            continue
        q = _Q.findall(text)
        if not q:
            continue
        p = os.path.expandvars(q[-1]).replace("\\\\", "\\")
        p = re.sub(r"(?<!^)(?<!:)//+", "/", p)            # «Project//Assets» のような重なりを 1 本に
        if not (os.path.isabs(p) or re.match(r"^[A-Za-z]:[\\/]", p)) and base:
            p = os.path.join(base, p)
        p = os.path.normpath(p)
        m = _NS.search(text)
        out.append((p, m.group(1) if m else ""))
    return out


def file_requires(path, max_lines=HEADER_MAX_LINES):
    """.ma / .mb のプラグイン名の一覧（maya 以外）。読めなければ []。"""
    low = path.lower()
    try:
        if low.endswith(".ma"):
            return [n for n, _s, _e in requires_of(read_header(path, max_lines))]
        if low.endswith(".mb"):
            return [n for n, _s, _e in requires_of_mb(path)]
    except Exception:
        pass
    return []


def sources(refs, names, avail=None, budget_sec=1.5, depth=2):
    """参照先のどれに «無いプラグイン» が書かれているか。

    戻り値 ({プラグイン名: [フルパス, ...]}, 調べ切れたか)。
    avail を渡すと、names に無い «参照先だけの無いプラグイン» も拾う。
    .ma の参照先はその先の参照も depth 段まで辿る（時間の上限つき）。"""
    t0 = time.monotonic()
    found = {}
    want = {n.lower(): n for n in names}
    queue = [(p, 1) for p in refs]
    seen = set()
    done = True
    while queue:
        p, lv = queue.pop(0)
        k = os.path.normcase(p)
        if k in seen:
            continue
        seen.add(k)
        if time.monotonic() - t0 > budget_sec:
            done = False
            break
        try:
            if not os.path.isfile(p):
                continue
        except OSError:
            continue
        try:
            from core import cloud_state
            if cloud_state.is_online_only(p):     # 読むとダウンロードが始まり止まる（実機 2026-12-11）
                continue
        except Exception:
            pass
        for n in file_requires(p, 2000):
            if n.lower() in want or (avail is not None and plugin_key(n) not in avail):
                key = want.get(n.lower(), n)
                lst = found.setdefault(key, [])
                if p not in lst:
                    lst.append(p)
        if lv < depth and p.lower().endswith(".ma"):
            try:
                for q in references_of(read_header(p, 2000), p):
                    queue.append((q, lv + 1))
            except Exception:
                pass
    return found, done


def _pour(src, dst, start, total, progress):
    """src の start から最後までを dst へ流し込む。progress(済んだバイト, 全体) を時々呼ぶ。"""
    src.seek(start)
    done = start
    if progress:
        progress(done, total)
    while True:
        chunk = src.read(8 * 1024 * 1024)
        if not chunk:
            break
        dst.write(chunk)
        done += len(chunk)
        if progress:
            progress(done, total)


def remove_requires(path, plugin_names, progress=None):
    """path（.ma）から、plugin_names の requires の文を消す。消した数を返す。

    先頭だけを書き換えて、残りはそのまま流し込む（数百 MB でも原文を変えない）。
    同じフォルダに一時ファイルを作ってから置き換える（途中で失敗しても元が残る）。"""
    want = {n.lower() for n in plugin_names}
    if not want:
        return 0
    lines = read_header(path)
    drop = set()
    for name, s, e in requires_of(lines):
        if name.lower() in want:
            drop.update(range(s, e + 1))
    if not drop:
        return 0
    head_bytes = sum(len(ln.encode("utf-8", "surrogateescape")) for ln in lines)
    tmp = path + ".mfmtmp"
    try:
        total = os.path.getsize(path)
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            for i, ln in enumerate(lines):
                if i not in drop:
                    dst.write(ln.encode("utf-8", "surrogateescape"))
            _pour(src, dst, head_bytes, total, progress)
        try:
            st = os.stat(path)
            os.chmod(tmp, st.st_mode)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return len([1 for name, s, e in requires_of(lines) if name.lower() in want])


# ── .mb（Maya バイナリ）────────────────────────────────────────────
# 中身は IFF 形式。先頭の HEAD グループの中に、プラグインの要求が «PLUG» の
# かたまり（名前\0 版\0）として並ぶ（Maya 2027 で保存した .mb で確認）。
#   FOR8 形式: タグ 4 + 空き 4 + 大きさ 8（ビッグエンディアン）、グループは型 4 の後に子
#   FOR4 形式: タグ 4 + 大きさ 4、グループは型 4 の後に子
# 末端のかたまりの中身は FOR8 なら 8、FOR4 なら 4 バイト境界まで詰め物が入る
# （グループ自身の大きさには詰め物は付かない）。実際の .mb で並びを確かめた。

def _mb_layout(head):
    import struct
    if head[:4] == b"FOR8":
        return 16, 20, (lambda b, o: struct.unpack(">Q", b[o + 8:o + 16])[0]), \
            (lambda n: struct.pack(">Q", n)), 8
    if head[:4] == b"FOR4":
        return 8, 12, (lambda b, o: struct.unpack(">I", b[o + 4:o + 8])[0]), \
            (lambda n: struct.pack(">I", n)), 4
    return None


def _pad(n, a):
    return (n + a - 1) // a * a


_GROUPS = (b"FOR8", b"FOR4", b"LIS8", b"LIST", b"CAT8", b"CAT ")


def mb_plugs(path, head_limit=4 * 1024 * 1024):
    """.mb の HEAD の PLUG を読む: ([(名前, 開始, 長さ)], HEAD の開始, 先頭の bytes)。

    2026-12-17（ユーザー報告: 無いプラグインが相当数ある .mb でクリーンアップが出ない）:
    HEAD が «最初の子» でない .mb、PLUG が HEAD の中の入れ子のグループにある .mb も読む。
    読めなかった時は理由を mfm_cleanup.log に残す（次の調査のため）。
    PLUG ごとの «含んでいるグループ» の位置は mb_plugs.parents に置く（消す時に大きさを直す）。"""
    mb_plugs.parents = {}
    with open(path, "rb") as f:
        buf = f.read(head_limit)
    lay = _mb_layout(buf)
    if not lay or buf[_mb_hdr(lay):_mb_hdr(lay) + 4] != b"Maya":
        _mb_log(path, "形式が違う（先頭 %r）" % buf[:12])
        return [], None, buf
    hdr, kids, rsize, _w, _o = lay
    a = 8 if hdr == 16 else 4
    top_end = min(len(buf), hdr + rsize(buf, 0))
    off, head_off = kids, None
    while off + hdr <= top_end:
        tag = buf[off:off + 4]
        size = rsize(buf, off)
        if tag in (b"FOR8", b"FOR4") and buf[off + hdr:off + hdr + 4] == b"HEAD":
            head_off = off
            break
        step = hdr + (size if tag in _GROUPS else _pad(size, a))
        if step <= 0:
            break
        off += step
    if head_off is None:
        _mb_log(path, "HEAD が見つからない")
        return [], None, buf
    out = []
    parents = {}
    refs = []

    def _walk(start, end, chain):
        p = start
        while p + hdr <= end and p + hdr <= len(buf):
            tag = buf[p:p + 4]
            size = rsize(buf, p)
            step = hdr + (size if tag in _GROUPS else _pad(size, a))
            if tag == b"PLUG":
                data = buf[p + hdr:p + hdr + size]
                name = data.split(b"\x00", 1)[0].decode("utf-8", "replace")
                out.append((name, p, step))
                parents[p] = list(chain)
            elif tag in (b"FREF", b"FRDI"):
                # 2026-12-18: 参照先（file -r / -rdi）。.mb でも参照先の «無いプラグイン» を辿るため
                data = buf[p + hdr:p + hdr + size]
                for part in data.split(b"\x00"):
                    t = part.lstrip(b"\x00\x01").decode("utf-8", "replace")
                    if t.lower().endswith((".ma", ".mb")) and ("/" in t or "\\" in t):
                        refs.append(t)
            elif tag in _GROUPS and size > 4:
                _walk(p + hdr + 4, p + hdr + size, chain + [p])     # 入れ子のグループの中も見る
            if step <= 0:
                break
            p += step
    _walk(head_off + kids, head_off + hdr + rsize(buf, head_off), [0, head_off])
    mb_plugs.parents = parents
    mb_plugs.refs = refs
    return out, head_off, buf


def _mb_ref_strings(path, limit=8 * 1024 * 1024):
    """.mb の FREF / FRDI（参照）の中のパスを先頭から辿って集める。HEAD の外のグループにある。"""
    with open(path, "rb") as f:
        buf = f.read(limit)
    lay = _mb_layout(buf)
    if not lay:
        return []
    hdr, kids, rsize, _w, _o = lay
    a = 8 if hdr == 16 else 4
    found = []

    def _walk(start, end, depth):
        p = start
        while p + hdr <= end and p + hdr <= len(buf):
            tag = buf[p:p + 4]
            size = rsize(buf, p)
            step = hdr + (size if tag in _GROUPS else _pad(size, a))
            if tag in (b"FREF", b"FRDI"):
                for part in buf[p + hdr:p + hdr + size].split(b"\x00"):
                    t = part.lstrip(b"\x00\x01").decode("utf-8", "replace")
                    if t.lower().endswith((".ma", ".mb")) and ("/" in t or "\\" in t):
                        found.append(t)
            elif tag in _GROUPS and size > 4 and depth < 3:
                inner = buf[p + hdr:p + hdr + 4]
                # 参照のグループと HEAD の中だけ見る（シーン本体の大きなグループは辿らない）
                if inner in (b"FREF", b"FRDI", b"HEAD") or depth == 0 and inner == b"Maya":
                    _walk(p + hdr + 4, p + hdr + size, depth + 1)
            if step <= 0:
                break
            p += step
    _walk(kids, min(len(buf), hdr + rsize(buf, 0)), 0)
    return found


def references_of_mb(path, scene_path=""):
    """.mb の参照先のフルパス（重複なし・順番どおり）。読めなければ []。"""
    try:
        raw = _mb_ref_strings(path)
    except Exception:
        return []
    base = os.path.dirname(scene_path or path)
    out, seen = [], set()
    for p in raw:
        p = os.path.expandvars(p)
        p = re.sub(r"(?<!^)(?<!:)//+", "/", p)
        if not (os.path.isabs(p) or re.match(r"^[A-Za-z]:[\\/]", p)) and base:
            p = os.path.join(base, p)
        p = os.path.normpath(p)
        k = os.path.normcase(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _mb_log(path, msg):
    try:
        from core import scene_cleanup as _sc
        _sc.clog(".mb の読み取り: %s: %s" % (msg, path))
    except Exception:
        pass


def _mb_hdr(lay):
    return lay[0]


def requires_of_mb(path):
    return [(n, s, s) for n, s, _l in mb_plugs(path)[0] if n.lower() not in BUILTIN]


def remove_requires_mb(path, plugin_names, progress=None):
    """.mb の HEAD から、plugin_names の PLUG を消す。消した数を返す。
    消した分だけ HEAD と全体の大きさを書き直し、残りはそのまま流し込む。"""
    want = {n.lower() for n in plugin_names}
    plugs, head_off, buf = mb_plugs(path)
    cut = [(s, ln) for n, s, ln in plugs if n.lower() in want]
    if not cut or head_off is None:
        return 0
    lay = _mb_layout(buf)
    hdr, _kids, rsize, wsize, szoff = lay
    parents = dict(getattr(mb_plugs, "parents", {}) or {})
    head_end = head_off + hdr + rsize(buf, head_off)
    head = bytearray(buf[:head_end])
    w = len(wsize(0))
    # 後ろから消す（前のかたまり・グループの位置はずれない）。消した分だけ、それを含む
    # グループ（全体・HEAD・入れ子。2026-12-17）の大きさを減らす
    for s_, ln in sorted(cut, reverse=True):
        for q in parents.get(s_, [0, head_off]):
            cur = rsize(bytes(head[q:q + hdr]), 0)
            head[q + szoff:q + szoff + w] = wsize(cur - ln)
        del head[s_:s_ + ln]
    tmp = path + ".mfmtmp"
    try:
        total = os.path.getsize(path)
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            dst.write(bytes(head))
            _pour(src, dst, head_end, total, progress)
        try:
            os.chmod(tmp, os.stat(path).st_mode)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return len(cut)


def remove_from(path, plugin_names, progress=None):
    """.ma / .mb のどちらでも、プラグインの記述を消す。消した数を返す。
    progress(済んだバイト, 全体) — 大きなファイルの書き換えの進み具合（任意）。"""
    low = path.lower()
    if low.endswith(".ma"):
        return remove_requires(path, plugin_names, progress)
    if low.endswith(".mb"):
        return remove_requires_mb(path, plugin_names, progress)
    return 0


def check(path, available, budget_sec=1.5):
    """開こうとしているファイルの点検。無いプラグインが 1 つも無ければ None。

    戻り値 {"path", "top": [このファイルにある無いプラグイン],
           "refs": {プラグイン名: [そのプラグインが書かれた参照先のフルパス]},
           "complete": 参照先を調べ切れたか}"""
    low = path.lower()
    if not low.endswith((".ma", ".mb")) or available is None:
        return None
    avail = {plugin_key(a) for a in available}
    top_all = file_requires(path)
    top = []
    for n in top_all:
        if plugin_key(n) not in avail and n not in top:
            top.append(n)
    refs, ns = [], {}
    if low.endswith(".ma"):
        try:
            rn = references_with_ns(read_header(path), path)
            refs = [p for p, _n in rn]
            ns = {p: n for p, n in rn}
        except Exception:
            refs = []
    else:
        # 2026-12-18（ユーザー報告: 無いプラグインが相当数ある .mb でクリーンアップが出ない／
        # 実行しても消えないまま開く）: .mb は参照先を辿っていなかった。無いプラグインの多くは参照先にある
        refs = references_of_mb(path, path)
    found, done = sources(refs, top, avail=avail, budget_sec=budget_sec) if refs else ({}, True)
    if not top and not found:
        return None
    return {"path": path, "top": top, "refs": found, "complete": done, "ref_ns": ns}
