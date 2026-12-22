"""Maya ASCII（.ma）に書かれたリファレンスを読む（Maya 不要）。

2026-12-16（実機の .ma で確認）: Maya は同じリファレンスを
  file -rdi 1 -ns "x" -rfn "xRN" … "path";   … 参照の宣言（深さ 1 = シーン直下）
  file -r -ns "x" -dr 1 -rfn "xRN" … "path"; … 実際の読み込み
の 2 回書く。«file -r» 側の -dr 1 は «後でまとめて読み込む» 印で、**読み込んで
いるリファレンスにも付く**（ロード状態ではない）。アンロードの印は宣言側の -dr。
"""
import os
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


# ── 変更（2026-12-16 ユーザー指示: 開く前に内容を確かめ、状態だけ変えて開く／ファイルへ一括適用）──
# ops: リファレンス 1 件ごとの dict
#   node, orig_path, orig_namespace, orig_loaded  … 読んだ時の値
#   path, namespace, loaded, delete               … 変更後（delete=True で削除）

def changed(op) -> bool:
    return bool(op.get("delete")) or op.get("path") != op.get("orig_path") or \
        op.get("namespace") != op.get("orig_namespace") or bool(op.get("loaded")) != bool(op.get("orig_loaded"))


def _q(s):
    return '"%s"' % s


def apply_to_text(content: str, ops) -> str:
    """変更を .ma の本文へ書き込んだ結果を返す（ファイルには書かない）。"""
    ops = [o for o in ops if changed(o)]
    if not ops:
        return content
    by_node = {o["node"]: o for o in ops if o.get("node")}
    out, pos = [], 0
    for m in _STMT.finditer(content):
        body = m.group(1)
        toks = _toks(body)
        node = _val(toks, "-rfn")
        o = by_node.get(node)
        if o is None:
            continue
        flags = [t for t in toks if not t.startswith('"')]
        is_decl = "-rdi" in flags
        if is_decl and _val(toks, "-rdi") != "1":
            continue                        # 入れ子の宣言は触らない
        out.append(content[pos:m.start()])
        pos = m.end()
        if o.get("delete"):
            # 行ごと消す（直後の改行も）
            if content[pos:pos + 2] == "\r\n":
                pos += 2
            elif content[pos:pos + 1] == "\n":
                pos += 1
            continue
        stmt = content[m.start():m.end()]
        if o["path"] != o["orig_path"]:
            # 最後の引用（ファイルのパス）だけを差し替える
            i = stmt.rfind(_q(o["orig_path"]))
            if i >= 0:
                stmt = stmt[:i] + _q(o["path"]) + stmt[i + len(_q(o["orig_path"])):]
        if o["namespace"] != o["orig_namespace"]:
            stmt = stmt.replace('-ns %s' % _q(o["orig_namespace"]), '-ns %s' % _q(o["namespace"]), 1)
        if is_decl and bool(o["loaded"]) != bool(o["orig_loaded"]):
            if o["loaded"]:
                stmt = re.sub(r'\s-dr 1(?=\s)', "", stmt, count=1)
            else:
                stmt = stmt.replace('-rfn %s' % _q(node), '-dr 1 -rfn %s' % _q(node), 1)
        out.append(stmt)
    out.append(content[pos:])
    text = "".join(out)
    for o in ops:
        node = o.get("node")
        if o.get("delete") and node:
            text = _drop_reference_node(text, node)
        elif o["namespace"] != o["orig_namespace"] and o["orig_namespace"]:
            # リファレンスの編集・接続に書かれた «旧NS:» を «新NS:» に（ノード名の頭だけ）
            old, new = o["orig_namespace"] + ":", o["namespace"] + ":"
            text = re.sub(r'(?<=["|])' + re.escape(old), new, text)
    return text


def _drop_reference_node(text, node):
    """削除したリファレンスのリファレンスノード（createNode reference と字下げの行・接続）を消す。"""
    lines = text.splitlines(True)
    out, skip = [], False
    head = 'createNode reference -n "%s"' % node
    for ln in lines:
        if skip:
            if ln.startswith(("\t", " ")):
                continue
            skip = False
        if ln.startswith(head):
            skip = True
            continue
        if ln.startswith("connectAttr ") and re.search(r'"%s\.' % re.escape(node), ln):
            continue
        out.append(ln)
    return "".join(out)


# 文の切れ目（次の行がこのどれかで始まる所）。ここでなら本文を分けて処理しても、
# 1 つの文・1 つの createNode の塊がまたがらない
_CUT_HEADS = ("createNode ", "connectAttr ", "select ", "file ", "relationship ")
_CHUNK = 4 * 1024 * 1024


def _last_cut(buf: str) -> int:
    best = -1
    for h in _CUT_HEADS:
        for nl in (";\n", ";\r\n"):
            i = buf.rfind(nl + h)
            if i >= 0:
                best = max(best, i + len(nl))
    return best


def _transform(src, dst, ops, progress=None, total=0, chunk=_CHUNK):
    """src を少しずつ読んで変更を当て、dst へ書く。大きなシーンを一度に処理すると、
    別スレッドでも正規表現の間は画面が止まる（GIL を放さない）ため、文の切れ目で分ける。"""
    buf = ""
    size = chunk
    while True:
        part = src.read(size)
        if progress and total:
            progress(min(99, int(src.buffer.tell() * 100 / total)))
        if not part:
            break
        buf += part
        cut = _last_cut(buf)
        if cut <= 0:
            size = min(size * 2, 64 * 1024 * 1024)     # 切れ目の無い大きな塊
            continue
        size = chunk
        dst.write(apply_to_text(buf[:cut], ops))
        buf = buf[cut:]
    dst.write(apply_to_text(buf, ops))


def apply_to_file(path: str, ops, progress=None) -> str:
    """変更をファイルへ書く。元のファイルは «<名前>.mfm_bak» に残す。戻り値はバックアップのパス。

    r161: 隣の一時ファイルへ全部書き終えてから入れ替える。途中で失敗しても元のファイルは
    そのまま残る。progress(パーセント) は書いている途中に呼ぶ（別スレッドで使う）。"""
    import shutil
    import stat as _st
    real = os.path.realpath(path)
    tmp = real + ".mfm_new"
    bak = path + ".mfm_bak"

    def _writable(p):
        try:
            os.chmod(p, _st.S_IWRITE | _st.S_IREAD)
        except OSError:
            pass
    try:
        with open(real, "r", encoding="utf-8", errors="surrogateescape", newline="") as f, \
                open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as g:
            _transform(f, g, ops, progress, os.path.getsize(real))
        # 前の控えが読み取り専用でも置き換えられるように（2026-12-22）
        if os.path.exists(bak):
            _writable(bak)
        try:
            os.replace(real, bak)
        except OSError:
            # 他のアプリが開いていて動かせない → 控えは写し、中身だけ書き換える
            shutil.copy2(real, bak)
            _writable(bak)
            try:
                shutil.copyfile(tmp, real)
            except OSError:
                try:
                    shutil.copyfile(bak, real)
                except OSError:
                    pass
                raise
        else:
            try:
                os.replace(tmp, real)
            except OSError:
                os.replace(bak, real)       # 元へ戻す
                raise
            _writable(bak)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return bak


_OPEN_SRC = r'''
import maya.cmds as cmds
def _mfm_refopen(path, ops, msg):
    if cmds.file(q=True, modified=True):
        r = cmds.confirmDialog(title='Maya File Manager', message=msg, button=['open', 'cancel'],
                               defaultButton='cancel', cancelButton='cancel', dismissString='cancel')
        if r != 'open':
            return 'Cancelled'
    try:
        # リファレンスは読み込まずに開き、変更を当ててから «ロードする» ものだけ読み込む
        cmds.file(path, open=True, force=True, loadReferenceDepth='none', prompt=False, ignoreVersion=True)
    except RuntimeError as e:
        if (cmds.file(q=True, sceneName=True) or '').replace('\\', '/').lower() != path.replace('\\', '/').lower():
            raise
        print('[Maya File Manager] 開く時のエラー（続行）: %s' % e)
    # 2026-12-18（ユーザー報告: 削除したのにアンロードで残る・NS を変えただけのカメラもアンロード）:
    # 1 件でも失敗すると残りが全部止まっていた（アンロードのままの NS 変更は Maya が受け付けない）。
    # 順番を «削除 → パス → ロード → NS → アンロード» にし、1 件ずつ失敗しても続ける。
    done, errs = [], []

    def _try(what, fn):
        try:
            fn()
            done.append(what)
        except Exception as e:
            errs.append('%s: %s' % (what, e))

    live = []
    for o in ops:
        rn = o['node']
        if not rn or not cmds.objExists(rn):
            errs.append('リファレンスノードが見つかりません: %s' % rn)
            continue
        if o.get('delete'):
            _try('remove ' + rn, lambda rn=rn: cmds.file(removeReference=True, referenceNode=rn))
        else:
            live.append(o)
    for o in live:
        rn = o['node']
        if o['path'] != o['orig_path']:
            _try('path ' + rn, lambda o=o, rn=rn: cmds.file(o['path'], loadReference=rn))
    for o in live:
        rn = o['node']
        ns_change = o['namespace'] != o['orig_namespace']
        try:
            loaded = cmds.referenceQuery(rn, isLoaded=True)
        except Exception:
            loaded = False
        # NS を変えるには一度読み込む必要がある（アンロード指定なら後で外す）
        if (o['loaded'] or ns_change) and not loaded:
            _try('load ' + rn, lambda rn=rn: cmds.file(loadReference=rn))
    for o in live:
        rn = o['node']
        if o['namespace'] != o['orig_namespace']:
            def _ns(rn=rn, new=o['namespace']):
                f = cmds.referenceQuery(rn, filename=True)
                cmds.file(f, edit=True, namespace=new)
            _try('ns ' + rn, _ns)
    for o in live:
        rn = o['node']
        if not o['loaded']:
            try:
                loaded = cmds.referenceQuery(rn, isLoaded=True)
            except Exception:
                loaded = False
            if loaded:
                _try('unload ' + rn, lambda rn=rn: cmds.file(unloadReference=rn))
    for e in errs:
        print('[Maya File Manager] リファレンスの変更に失敗: %s' % e)
    if errs:
        try:
            cmds.warning('[Maya File Manager] リファレンスの変更 %d 件に失敗しました（スクリプトエディタに詳細）' % len(errs))
        except Exception:
            pass
    print('[Maya File Manager] リファレンスを変更して開きました（ファイルは未保存）: %s' % ', '.join(done))
    return 'Opened'
'''


def open_code(path: str, ops, msg: str) -> str:
    """変更を当てた状態でシーンを開く（ファイルは書き換えない）。commandPort へ送る単一式。"""
    plain = [{k: o.get(k) for k in ("node", "orig_path", "orig_namespace", "path", "namespace", "loaded", "delete")}
             for o in ops]
    src = _OPEN_SRC + "_mfm_result = _mfm_refopen(%r, %r, %r)\n" % (path.replace("\\", "/"), plain, msg)
    return "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % src
