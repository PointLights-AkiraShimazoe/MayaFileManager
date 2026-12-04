# -*- coding: utf-8 -*-
"""シーンクリーンアップ: 開く前に、よく出るエラー・警告の元をファイルから直す（r158 拡張）。

ユーザー指示 2026-12-02〜04:
  «修正したファイルを開いた時に出るエラーやワーニングを調査し、代表的なよく出る物で
    直せるものなら、プラグインの件以外も今作っている機能に組み込んで直したい»
  «設定名はシーンクリーンアップ。対応している内容別のカテゴリで表示»

扱う項目（実際のシーン A01_03.ma ／ 参照先 cam_default.ma で原因を確かめたもの）:
  plugin    … この PC に無いプラグインの requires（core/stale_plugins が担当）
  usd       … UsdDefaultSettings ノード。mayaUsd を読み込んだ状態で保存すると自動で作られ、
              シーンに mayaUsd の requires が無いと開く時に «Unrecognized node type»。
              A: ノードを消す ／ B: mayaUsd の requires を足して読み込ませる
  techenum  … 参照編集に残った dx11Shader の techniqueEnum の addAttr（種類 1 の編集）。
              今の fx の技法と違うと «New enum values … incompatible» が数十件出る。
              消しても dx11Shader が fx から作り直し、選んでいる値（setAttr .te）は残る
  locknode  … 参照先の «select -ne :共有ノード» の直後の «lockNode -l 0 -lu 1;»。
              リファレンスでは共有ノードを選べず «You must either select the affected nodes…»
  fps       … 参照先と開くファイルのフレームレートが違う（情報のみ。直さない）

.ma だけを対象にする（.mb の中は plugin 以外は扱わない）。
"""
import mmap
import os
import re
import time

from core import stale_plugins as sp

USD_PLUGIN = "mayaUsdPlugin"
USD_NODE = b"createNode UsdDefaultSettings "
TECH_EDIT = re.compile(rb'^\t+1 "[^"]*" "techniqueEnum" "te" ')
LOCK_AFTER_SHARED = re.compile(rb"(?m)^select -ne :[^\n]*\n(?:\t[^\n]*\n)*lockNode -l 0 -lu 1;\r?$")
CATS = ("plugin", "usd", "techenum", "locknode", "fps")
TIME_UNITS = {"game": 15, "film": 24, "pal": 25, "ntsc": 30, "show": 48, "palf": 50, "ntscf": 60}


def _mm(path):
    f = open(path, "rb")
    try:
        if os.path.getsize(path) == 0:
            f.close()
            return None, None
        return f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        f.close()
        return None, None


def time_unit(header_lines):
    for ln in header_lines:
        m = re.match(r"currentUnit .*-t (\w+)", ln)
        if m:
            return m.group(1)
    return ""


def fps_text(unit):
    n = TIME_UNITS.get(unit)
    if n:
        return "%d fps" % n
    m = re.match(r"(\d+(?:\.\d+)?)fps", unit or "")
    return (m.group(1) + " fps") if m else (unit or "?")


def scan_ma(path, is_ref=False):
    """1 つの .ma の点検。{"usd": bool, "techenum": 件数, "locknode": 件数, "unit": 時間単位}。"""
    out = {"usd": False, "techenum": 0, "locknode": 0, "unit": ""}
    if not path.lower().endswith(".ma") or not os.path.isfile(path):
        return out
    head = sp.read_header(path)
    out["unit"] = time_unit(head)
    has_usd_req = any(n.lower() == USD_PLUGIN.lower() for n, _s, _e in sp.requires_of(head))
    f, mm = _mm(path)
    if mm is None:
        return out
    try:
        if not has_usd_req and mm.find(USD_NODE) >= 0:
            out["usd"] = True
        key = b'" "techniqueEnum" "te" " -e'
        i = mm.find(key)
        while i >= 0:
            ls = mm.rfind(b"\n", 0, i) + 1
            if TECH_EDIT.match(mm[ls:i + len(key)]):
                out["techenum"] += 1
            i = mm.find(key, i + 1)
        if is_ref:
            out["locknode"] = len(LOCK_AFTER_SHARED.findall(mm))
    finally:
        mm.close()
        f.close()
    return out


def check_extras(path, refs, budget_sec=1.5):
    """開くファイルと参照先（.ma）の点検。{ファイル: scan_ma の結果} の何かあるものだけと、
    開くファイルの時間単位。"""
    t0 = time.monotonic()
    found = {}
    top = scan_ma(path, is_ref=False)
    top_unit = top.get("unit", "")
    if top["usd"] or top["techenum"]:
        found[path] = top
    for r in refs:
        if time.monotonic() - t0 > budget_sec:
            break
        try:
            s = scan_ma(r, is_ref=True)
        except Exception:
            continue
        s["fps_diff"] = bool(s["unit"] and top_unit and s["unit"] != top_unit)
        if s["usd"] or s["techenum"] or s["locknode"] or s["fps_diff"]:
            found[r] = s
    return found, top_unit


def check(path, available, budget_sec=1.5):
    """stale_plugins.check にプラグイン以外の項目（extras）を足す。何も無ければ None。"""
    if not str(path).lower().endswith((".ma", ".mb")) or available is None:
        return None
    info = sp.check(path, available, budget_sec)
    refs, ns = [], {}
    if path.lower().endswith(".ma"):
        try:
            rn = sp.references_with_ns(sp.read_header(path), path)
            refs = [p for p, _n in rn]
            ns = {p: n for p, n in rn}
        except Exception:
            refs = []
    try:
        extras, unit = check_extras(path, refs, budget_sec)
    except Exception:
        extras, unit = {}, ""
    if info is None and not extras:
        return None
    if info is None:
        info = {"path": path, "top": [], "refs": {}, "complete": True, "ref_ns": ns}
    info["extras"] = extras
    info["unit"] = unit
    info["usd_available"] = any(sp.plugin_key(a) == USD_PLUGIN.lower() for a in available)
    return info


# ── 書き換え ─────────────────────────────────────────────────
def apply(path, ops, progress=None):
    """ops = {"plugins": [名前], "usd": "remove"|"require"|None, "techenum": bool, "locknode": bool}。
    直した件数の辞書を返す。プラグインだけなら速い道（stale_plugins）を使う。"""
    ops = dict(ops or {})
    names = list(ops.get("plugins") or [])
    body = (ops.get("usd") == "remove" or ops.get("techenum") or ops.get("locknode"))
    res = {"plugins": 0, "usd": 0, "techenum": 0, "locknode": 0}
    if not path.lower().endswith(".ma"):
        if names:
            res["plugins"] = sp.remove_from(path, names, progress)
        return res
    if not body and ops.get("usd") != "require":
        if names:
            res["plugins"] = sp.remove_from(path, names, progress)
        return res
    return _rewrite_ma(path, names, ops, progress, res)


def _rewrite_ma(path, names, ops, progress, res):
    want = {n.lower() for n in names}
    head = sp.read_header(path)
    drop = set()
    for name, s, e in sp.requires_of(head):
        if name.lower() in want:
            drop.update(range(s, e + 1))
            res["plugins"] += 1
    add_req = ops.get("usd") == "require"
    total = os.path.getsize(path)
    tmp = path + ".mfmtmp"
    done = 0
    last_pct = [-1]

    def _prog():
        if progress:
            pct = int(100 * done / total) if total else 100
            if pct != last_pct[0]:
                last_pct[0] = pct
                progress(done, total)
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            # 先頭（requires の並ぶ所）
            for i, ln in enumerate(head):
                b = ln.encode("utf-8", "surrogateescape")
                done += len(b)
                if i in drop:
                    continue
                dst.write(b)
                if add_req and ln.startswith("requires maya "):
                    nl = "\r\n" if ln.endswith("\r\n") else "\n"
                    dst.write(('requires "%s" "1.0";%s' % (USD_PLUGIN, nl)).encode("utf-8"))
                    res["usd"] = 1
                    add_req = False
            src.seek(done)
            in_ed = False          # dataReferenceEdits の中
            group = None           # [見出し行の位置(出力内), 件数, 消した数, 見出し行] を後で直す
            buf = []               # 参照編集の塊は書き換えが要るので溜めてから出す
            skip_usd = False
            prev_select_shared = False
            pending_lock = None
            for raw in src:
                done += len(raw)
                if done % (8 * 1024 * 1024) < len(raw):
                    _prog()
                # USD の設定ノードの塊を消す（createNode 行から、次の «字下げで始まらない行» の手前まで。
                # 直後の «lockNode -l 1 ;» もこのノードのもの）
                if skip_usd:
                    if raw.startswith(b"\t") or raw.startswith(b"lockNode -l 1"):
                        continue
                    skip_usd = False
                if ops.get("usd") == "remove" and raw.startswith(USD_NODE):
                    skip_usd = True
                    res["usd"] += 1
                    continue
                # 共有ノードの select の直後の lockNode -l 0 -lu 1;
                if ops.get("locknode"):
                    if raw.startswith(b"select -ne :"):
                        prev_select_shared = True
                    elif raw.startswith(b"lockNode -l 0 -lu 1;") and prev_select_shared:
                        prev_select_shared = False
                        res["locknode"] += 1
                        continue
                    elif not raw.startswith(b"\t"):
                        prev_select_shared = False
                # 参照編集
                if ops.get("techenum"):
                    if not in_ed and raw.lstrip().startswith(b'setAttr ".ed" -type "dataReferenceEdits"'):
                        in_ed = True
                        buf = [raw]
                        continue
                    if in_ed:
                        buf.append(raw)
                        if raw.rstrip().endswith(b";"):
                            in_ed = False
                            out, n = _fix_ref_edits(buf)
                            res["techenum"] += n
                            dst.write(b"".join(out))
                            buf = []
                        continue
                dst.write(raw)
            if buf:
                dst.write(b"".join(buf))
        _prog()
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
    return res


_GROUP_HEAD = re.compile(rb'^(\t+)"([^"]*)" (\d+)(\r?\n)$')


def _fix_ref_edits(lines):
    """dataReferenceEdits の塊から techniqueEnum の addAttr（種類 1）を消し、
    各グループの件数を直す。(新しい行, 消した数)。"""
    out = []
    removed = 0
    head_idx = None
    cut = 0
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = _GROUP_HEAD.match(ln)
        if m:
            if head_idx is not None and cut:
                out[head_idx] = _recount(out[head_idx], cut)
            head_idx, cut = len(out), 0
            out.append(ln)
            i += 1
            continue
        if TECH_EDIT.match(ln) and not ln.rstrip().endswith(b";"):
            removed += 1
            cut += 1
            i += 1
            # 直後の空の区切り行（字下げだけ）も一緒に消す
            if i < len(lines) and lines[i].strip() == b"":
                i += 1
            continue
        out.append(ln)
        i += 1
    if head_idx is not None and cut:
        out[head_idx] = _recount(out[head_idx], cut)
    return out, removed


def _recount(line, cut):
    m = _GROUP_HEAD.match(line)
    if not m:
        return line
    n = max(0, int(m.group(3)) - cut)
    return b'%s"%s" %d%s' % (m.group(1), m.group(2), n, m.group(4))
