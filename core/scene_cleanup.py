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


def clog(msg):
    """点検の記録（~/.maya_file_manager/logs/mfm_cleanup.log）。どこで時間が掛かったか・
    止まったかを後から追えるようにする（実機 2026-12-11: 参照の多い大きなシーンで点検が終わらなかった）。"""
    try:
        import threading
        from core.log_dir import user_log_dir
        p = os.path.join(user_log_dir(), "mfm_cleanup.log")
        try:
            if os.path.getsize(p) > 2 * 1024 * 1024:
                os.replace(p, p + ".1")
        except OSError:
            pass
        with open(p, "a", encoding="utf-8") as f:
            f.write("[%s %s] %s\n" % (time.strftime("%m-%d %H:%M:%S"),
                                      threading.current_thread().name, msg))
    except Exception:
        pass


def readable(path):
    """点検で中身を読んでよいか。無いファイルと «オンラインのみ»（読むとダウンロードが
    始まり、終わるまで止まる）は読まない。"""
    try:
        if not os.path.isfile(path):
            return False
    except OSError:
        return False
    try:
        from core import cloud_state
        if cloud_state.is_online_only(path):
            clog("オンラインのみのため読まない: %s" % path)
            return False
    except Exception:
        pass
    return True
USD_NODE = b"createNode UsdDefaultSettings "
TECH_KEY = b'"techniqueEnum" "te" '
_TECH_FULL = re.compile(rb'^\t+1 "[^"]*" ?\r?\n?\t*"techniqueEnum" "te" ?\r?\n?\t*" -e ')
LOCK_AFTER_SHARED = re.compile(rb"(?m)^select -ne :[^\n]*\n(?:\t[^\n]*\n)*lockNode -l 0 -lu 1;\r?$")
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


_WINDOW = 8 * 1024 * 1024


def _find(mm, needle, start=0):
    """mm.find を 8 MB ずつ区切って行う（1 回の C 呼び出しで GIL を長く握らない。
    実機 2026-12-06: 点検中の窓が白いままだった）。"""
    import time as _t
    n = len(mm)
    pos = start
    while pos < n:
        end = min(n, pos + _WINDOW + len(needle))
        i = mm.find(needle, pos, end)
        if i >= 0:
            return i
        pos += _WINDOW
        _t.sleep(0)
    return -1


def _finditer(mm, pattern, overlap=256 * 1024):
    """正規表現を 8 MB ずつ（重なりつき）の区切りで探す。開始位置の重複は除く。"""
    import time as _t
    n = len(mm)
    pos = 0
    seen = set()
    while pos < n:
        end = min(n, pos + _WINDOW + overlap)
        for m in pattern.finditer(mm, pos, end):
            if m.start() not in seen and (m.end() < end or end == n):
                seen.add(m.start())
                yield m
        if end == n:
            break
        pos += _WINDOW
        _t.sleep(0)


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


def tech_edit_span(mm, i):
    """i（TECH_KEY の位置）を含む techniqueEnum の addAttr の範囲（行頭, 行末の次）。違えば None。

    Maya は 1 件が長いと «1 "ノード" "techniqueEnum" "te" » と «" -e …"» を 2 行に分けて書く
    （r167、2026-12-25: 長い名前のノード 3 件が、点検にも整理にも掛からず残っていた）。
    文の最後（«;» で終わる行）の物は、消すと文が壊れるので対象にしない。"""
    size = len(mm)

    def end_of(p):
        e = mm.find(b"\n", p)
        return size if e < 0 else e + 1
    ls = mm.rfind(b"\n", 0, i) + 1
    if mm[ls:i].strip() == b"" and ls > 0:           # ノード名の後で折り返した
        ls = mm.rfind(b"\n", 0, ls - 1) + 1
    le = end_of(i)
    if mm[i + len(TECH_KEY.rstrip()):le].strip() == b"":  # "te" の後で折り返した
        le = end_of(le)
    rec = mm[ls:le]
    if not _TECH_FULL.match(rec) or not rec.rstrip().endswith(b'"'):
        return None
    return ls, le


def scan_ma(path, is_ref=False):
    """1 つの .ma の点検。{"usd": bool, "techenum": 件数, "locknode": 件数, "unit": 時間単位}。"""
    out = {"usd": False, "techenum": 0, "locknode": 0, "unit": ""}
    if not path.lower().endswith(".ma") or not readable(path):
        return out
    head = sp.read_header(path)
    out["unit"] = time_unit(head)
    has_usd_req = any(n.lower() == USD_PLUGIN.lower() for n, _s, _e in sp.requires_of(head))
    f, mm = _mm(path)
    if mm is None:
        return out
    try:
        if not has_usd_req and _find(mm, USD_NODE) >= 0:
            out["usd"] = True
        i = _find(mm, TECH_KEY)
        while i >= 0:
            if tech_edit_span(mm, i):
                out["techenum"] += 1
            i = _find(mm, TECH_KEY, i + 1)
        if is_ref:
            out["locknode"] = sum(1 for _m in _finditer(mm, LOCK_AFTER_SHARED))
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
    clog("開くファイル %.2f 秒: %s" % (time.monotonic() - t0, path))
    top_unit = top.get("unit", "")
    if top["usd"] or top["techenum"]:
        found[path] = top
    for r in refs:
        if time.monotonic() - t0 > budget_sec:
            break
        t1 = time.monotonic()
        try:
            s = scan_ma(r, is_ref=True)
        except Exception as e:
            clog("参照先の点検で例外: %s (%s)" % (r, e))
            continue
        clog("参照先 %.2f 秒: %s" % (time.monotonic() - t1, r))
        s["fps_diff"] = bool(s["unit"] and top_unit and s["unit"] != top_unit)
        if s["usd"] or s["techenum"] or s["locknode"] or s["fps_diff"]:
            found[r] = s
    return found, top_unit


_CACHE = {}


def _cache_key(path, available):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns,
            hash(frozenset(sp.plugin_key(a) for a in available)))


def check(path, available, budget_sec=1.5):
    """stale_plugins.check にプラグイン以外の項目（extras）を足す。何も無ければ None。
    同じファイル（大きさ・更新時刻が同じ）は覚えておき、2 回目からは読まない。"""
    if not str(path).lower().endswith((".ma", ".mb")) or available is None:
        return None
    key = _cache_key(path, available)
    if key is not None and key in _CACHE:
        import copy
        return copy.deepcopy(_CACHE[key])
    res = _check(path, available, budget_sec)
    if key is not None and (res is None or res.get("complete", True)):
        import copy
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = copy.deepcopy(res)
    return res


def _check(path, available, budget_sec=1.5):
    t0 = time.monotonic()
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    clog("点検の開始: %s (%d バイト)" % (path, size))
    info = sp.check(path, available, budget_sec)
    clog("プラグインの点検 %.2f 秒" % (time.monotonic() - t0))
    refs, ns = [], {}
    if path.lower().endswith(".ma"):
        try:
            rn = sp.references_with_ns(sp.read_header(path), path)
            refs = [p for p, _n in rn]
            ns = {p: n for p, n in rn}
        except Exception:
            refs = []
    elif path.lower().endswith(".mb"):
        refs = sp.references_of_mb(path, path)       # 2026-12-18: .mb も参照先を辿る
    try:
        extras, unit = check_extras(path, refs, budget_sec)
    except Exception:
        extras, unit = {}, ""
    clog("点検の終了 %.2f 秒（参照先 %d）" % (time.monotonic() - t0, len(refs)))
    if info is None and not extras:
        return None
    if info is None:
        info = {"path": path, "top": [], "refs": {}, "complete": True, "ref_ns": ns}
    info["extras"] = extras
    info["unit"] = unit
    info["usd_available"] = any(sp.plugin_key(a) == USD_PLUGIN.lower() for a in available)
    return info


def needs_dialog(info, rules):
    """クリーンアップの窓を出すか。2026-12-18（ユーザー指示: 何も問題が無い時は開かずに Maya で開く）。

    出すのは «決めること・やること» がある時だけ:
      * プラグイン: 未判別、または «削除» と登録したもの（«残す» と登録したものは問題ではない）
      * USD・techniqueEnum・lockNode: 未判別、または «残す／何もしない» 以外に登録したもの
    フレームレートの違いは情報だけ（直さない）なので、それだけなら出さない。"""
    if not isinstance(info, dict):
        return False
    from core import cleanup_rules as cr
    prules = {k.lower(): v for k, v in cr.plugin_rules(rules).items()}
    names = list(info.get("top") or []) + list((info.get("refs") or {}).keys())
    for n in names:
        r = prules.get(str(n).lower())
        if r is None or r.get("remove"):
            return True
    cl = cr.cleanup_rules(rules)
    for _p, e in (info.get("extras") or {}).items():
        for item in cr.ITEMS:
            if e.get(item):
                saved = cl.get(item)
                if saved is None or saved != "keep":
                    return True
    return False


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
    """直す所だけを探して（mmap）、その間はまとめて写す。数百 MB でも 1 行ずつ読まない
    （実機 2026-12-05: «処理に時間がかかりすぎている»）。"""
    want = {n.lower() for n in names}
    head = sp.read_header(path)
    edits = []                       # [(開始, 終了, 置き換え)]
    off = 0
    req_maya_end = None
    for i, ln in enumerate(head):
        b = ln.encode("utf-8", "surrogateescape")
        if ln.startswith("requires maya ") and req_maya_end is None:
            req_maya_end = off + len(b)
        off += len(b)
    # 先頭の requires（プラグイン）
    offs = []
    o = 0
    for ln in head:
        offs.append(o)
        o += len(ln.encode("utf-8", "surrogateescape"))
    offs.append(o)
    for name, st, en in sp.requires_of(head):
        if name.lower() in want:
            edits.append((offs[st], offs[en + 1], b""))
            res["plugins"] += 1
    if ops.get("usd") == "require" and req_maya_end is not None:
        nl = b"\r\n" if head and head[0].endswith("\r\n") else b"\n"
        edits.append((req_maya_end, req_maya_end, b'requires "%s" "1.0";' % USD_PLUGIN.encode() + nl))
        res["usd"] = 1
    f, mm = _mm(path)
    if mm is None:
        return res
    try:
        size = len(mm)

        def line_at(pos):
            ls = mm.rfind(b"\n", 0, pos) + 1
            le = mm.find(b"\n", pos)
            return ls, (size if le < 0 else le + 1)
        if ops.get("usd") == "remove":
            i = _find(mm, USD_NODE)
            while i >= 0:
                if i == 0 or mm[i - 1:i] == b"\n":
                    _ls, e = line_at(i)
                    while e < size:
                        ns, ne = e, line_at(e)[1]
                        nxt = mm[ns:ne]
                        if nxt.startswith(b"\t") or nxt.startswith(b"lockNode -l 1"):
                            e = ne
                            continue
                        break
                    edits.append((i, e, b""))
                    res["usd"] += 1
                i = _find(mm, USD_NODE, i + 1)
        if ops.get("techenum"):
            heads = {}
            i = _find(mm, TECH_KEY)
            while i >= 0:
                span = tech_edit_span(mm, i)
                ls, le = span or line_at(i)
                if span:
                    e = le
                    ns, ne = le, line_at(le)[1] if le < size else le
                    if le < size and mm[ns:ne].strip() == b"":
                        e = ne                       # 直後の区切りの空行も
                    edits.append((ls, e, b""))
                    res["techenum"] += 1
                    # このグループの見出し（"名前" 件数）を上へ探す
                    p = ls
                    while p > 0:
                        ps = mm.rfind(b"\n", 0, p - 1) + 1
                        prev = mm[ps:p]
                        if _GROUP_HEAD.match(prev):
                            h = heads.setdefault(ps, [p, prev, 0])
                            h[2] += 1
                            break
                        if prev.lstrip().startswith(b'setAttr ".ed"'):
                            break
                        p = ps
                i = _find(mm, TECH_KEY, le)
            for ps, (pe, line, cut) in heads.items():
                edits.append((ps, pe, _recount(line, cut)))
        if ops.get("locknode"):
            for m in _finditer(mm, LOCK_AFTER_SHARED):
                ls, le = line_at(m.end() - 1)
                edits.append((ls, le, b""))
                res["locknode"] += 1
        edits.sort(key=lambda x: (x[0], x[1]))
        tmp = path + ".mfmtmp"
        try:
            with open(tmp, "wb") as dst:
                pos = 0
                done = 0
                chunk = 8 * 1024 * 1024

                def pour(a, b_):
                    nonlocal done
                    while a < b_:
                        e_ = min(b_, a + chunk)
                        dst.write(mm[a:e_])
                        done += e_ - a
                        a = e_
                        if progress:
                            progress(done, size)
                for st, en, rep in edits:
                    if st < pos:             # 重なり（同じ所を 2 度）は飛ばす
                        continue
                    pour(pos, st)
                    dst.write(rep)
                    done += en - st
                    pos = en
                pour(pos, size)
                if progress:
                    progress(size, size)
        except BaseException:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            raise
    finally:
        mm.close()
        f.close()
    try:
        os.chmod(tmp, os.stat(path).st_mode)
    except OSError:
        pass
    os.replace(tmp, path)
    return res


_GROUP_HEAD = re.compile(rb'^(\t+)"([^"]*)" (\d+)(\r?\n)$')


def _recount(line, cut):
    m = _GROUP_HEAD.match(line)
    if not m:
        return line
    n = max(0, int(m.group(3)) - cut)
    return b'%s"%s" %d%s' % (m.group(1), m.group(2), n, m.group(4))


# ── 開いた後の片付け（2026-12-17）───────────────────────────────────────
_POST_SRC = r'''
import maya.cmds as cmds
def _mfm_post(names):
    try:
        cmds.progressWindow(endProgress=True)        # シーンクリーンアップの進み具合の窓を必ず閉じる
    except Exception:
        pass
    want = set(n.lower() for n in names)
    def _key(n):
        n = (n or '').lower()
        for e in ('.mll', '.py', '.so', '.bundle', '.nll.dll', '.dll'):
            if n.endswith(e):
                return n[:-len(e)]
        return n
    gone_nodes = 0
    for n in cmds.ls(type=['unknown', 'unknownDag', 'unknownTransform']) or []:
        try:
            if _key(cmds.unknownNode(n, q=True, plugin=True)) in want and cmds.objExists(n):
                cmds.lockNode(n, lock=False)
                cmds.delete(n)
                gone_nodes += 1
        except Exception:
            pass
    gone = []
    for p in cmds.unknownPlugin(q=True, list=True) or []:
        if _key(p) in want:
            try:
                cmds.unknownPlugin(p, remove=True)
                gone.append(p)
            except Exception as e:
                print('[Maya File Manager] 外せなかったプラグインの要求: %s (%s)' % (p, e))
    print('[Maya File Manager] シーンクリーンアップ（開いた後）: 要求 %d 件・不明なノード %d 個を外しました（未保存）'
          % (len(gone), gone_nodes))
    return 'post:%d:%d' % (len(gone), gone_nodes)
'''


def post_open_code(names):
    """開いたシーンで、選んだプラグインの要求と不明なノードを外す（commandPort へ送る単一式）。"""
    src = _POST_SRC + "_mfm_result = _mfm_post(%r)\n" % (list(names),)
    return "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % src
