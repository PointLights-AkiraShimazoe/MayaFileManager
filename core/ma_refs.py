"""Maya ASCII（.ma）に書かれたリファレンスを読む（Maya 不要）。

2026-12-16（実機の .ma で確認）: Maya は同じリファレンスを
  file -rdi 1 -ns "x" -rfn "xRN" … "path";   … 参照の宣言（深さ 1 = シーン直下）
  file -r -ns "x" -dr 1 -rfn "xRN" … "path"; … 実際の読み込み
の 2 回書く。«file -r» 側の -dr 1 は «後でまとめて読み込む» 印で、**読み込んで
いるリファレンスにも付く**（ロード状態ではない）。アンロードの印は宣言側の -dr。
"""
import re
from typing import Dict, List

_STMT = re.compile(r'^\s*file\s((?:[^;"]|"[^"]*")*);', re.MULTILINE)
_TOK = re.compile(r'"[^"]*"|\S+')


def _toks(body):
    return _TOK.findall(body)


def _val(toks, flag):
    if flag in toks:
        i = toks.index(flag)
        if i + 1 < len(toks):
            return toks[i + 1].strip('"')
    return ""


def parse_text(content: str) -> List[Dict]:
    """[{"node", "namespace", "path", "loaded"}, ...]（シーン直下のリファレンスだけ）。"""
    top, decl = [], {}
    for body in _STMT.findall(content or ""):
        toks = _toks(body)
        flags = [t for t in toks if not t.startswith('"')]
        quoted = [t for t in toks if t.startswith('"')]
        if not quoted:
            continue
        if "-r" in flags:
            top.append(toks)
        elif "-rdi" in flags and _val(toks, "-rdi") == "1":
            decl[_val(toks, "-rfn") or quoted[-1].strip('"')] = toks
    out = []
    src = top or list(decl.values())
    for toks in src:
        path = [t for t in toks if t.startswith('"')][-1].strip('"')
        node = _val(toks, "-rfn")
        d = decl.get(node or path) if top else toks
        loaded = True
        if d is not None and _val(d, "-dr") == "1":
            loaded = False
        out.append({"node": node, "namespace": _val(toks, "-ns"), "path": path, "loaded": loaded})
    return out


def parse_file(path: str) -> List[Dict]:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        # リファレンスの行はファイルの先頭（requires の前後）にまとまっている。
        # 大きなシーンを丸ごと読まないよう、createNode が出たら打ち切る。
        buf = []
        for line in f:
            if line.startswith("createNode "):
                break
            buf.append(line)
    return parse_text("".join(buf))


# 接続中の Maya から «今のシーンのリファレンス» を取る（commandPort へ送る単一式）
_SCENE_REFS_SRC = """
import json
import maya.cmds as cmds
_out = []
for _n in cmds.ls(type='reference') or []:
    if _n == 'sharedReferenceNode' or _n.endswith('_UNKNOWN_REF_NODE_'):
        continue
    try:
        if cmds.referenceQuery(_n, parent=True, referenceNode=True):
            continue          # 入れ子（リファレンスの中のリファレンス）は出さない
    except Exception:
        pass
    try:
        _out.append({'node': _n,
                     'namespace': (cmds.referenceQuery(_n, namespace=True) or '').lstrip(':'),
                     'path': cmds.referenceQuery(_n, filename=True, withoutCopyNumber=True),
                     'loaded': bool(cmds.referenceQuery(_n, isLoaded=True))})
    except Exception:
        pass
_mfm_result = 'MFMREFS:' + json.dumps(_out)
"""
SCENE_REFS_CODE = "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % _SCENE_REFS_SRC


def parse_scene_refs(reply) -> List[Dict]:
    import json
    s = str(reply or "")
    i = s.find("MFMREFS:")
    if i < 0:
        return []
    try:
        return json.loads(s[i + len("MFMREFS:"):].strip().splitlines()[0])
    except Exception:
        return []
