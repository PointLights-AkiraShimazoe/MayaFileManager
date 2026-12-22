# -*- coding: utf-8 -*-
"""名前変更・移動・削除を Perforce にも記録する（r164、2026-12-22 ユーザー OK）。

手元のファイルは Manager が変え、ここは **サーバーの記録だけ** を合わせる（全部 -k ＝
手元のファイルに触らない）。対象は «自分がチェックアウト／追加しているファイル» だけ。
チェックアウトしていない物（«書き込み可能にして…» を選んだ物）には何もしない。

  名前変更・移動 … p4 move -k 旧 新
      既にあるファイルへの上書き・ワークスペースの外への移動は move できないので、
      旧だけ «削除» にする（上書き先は先に p4 edit 済み）
  削除           … p4 revert -k → p4 delete -k（追加しただけの物は revert -k だけ）
  取り消し       … 逆をたどり、元の状態（編集中／追加・変更リスト）に戻す

手順は本物の p4d（2024.1）で確かめた。統合・分岐中（integrate / branch）のファイルは、
revert すると統合の記録が消えるので触らない。Qt は使わない。

順番: p4 の呼び出しは全部 1 本の列（_QUEUE）で行う。前の記録が終わる前に次の操作の
状態を調べると、«まだ開いていない» と誤って記録が抜けるため。"""
import os
from concurrent.futures import ThreadPoolExecutor

from core.diag import swallow as _swallow

_OPEN = ("edit", "add", "move/add")
_CANT_MOVE = ("can't move to an existing file", "not in client view", "is not under")
_QUEUE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mfm-p4-record")


def esc(p: str) -> str:
    """p4 の引数用（@ # * % はリビジョン指定などの意味を持つ）。"""
    return p.replace("%", "%25").replace("@", "%40").replace("#", "%23").replace("*", "%2A")


def _nc(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _under(p: str, top: str) -> bool:
    a, b = _nc(p), _nc(top)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _log(msg: str):
    try:
        from core.undo_stack import _log as f
        f("p4-record: " + msg)
    except Exception as _e:
        _swallow(_e, "core/p4_record.py _log")


def client_for(prov, directory: str) -> str:
    """そのフォルダのワークスペース名。リンク越しの表記なら実体でも引く（UI スレッドで
    呼ばない。リンク先へ問い合わせることがある）。"""
    n = prov.client_for(directory)
    if not n:
        from core.integrations.base import resolve_link_prefix
        real = resolve_link_prefix(directory)
        if _nc(real) != _nc(directory):
            n = prov.client_for(real)
    return n or ""


def _blocks(out: str):
    """-ztag の出力を辞書の並びに。"""
    res, cur = [], {}
    for ln in out.splitlines() + [""]:
        if ln.startswith("... "):
            k, _s, v = ln[4:].partition(" ")
            if k in cur:
                res.append(cur)
                cur = {}
            cur[k] = v.strip()
        elif cur:
            res.append(cur)
            cur = {}
    return res


class P4Record:
    """1 回の操作の記録。capture →（手元の変更）→ apply → undo / redo。"""

    def __init__(self, provider, timeout: float = 30.0):
        self.prov = provider
        self.timeout = timeout
        self.items = []
        self.done = []         # [(種類, item)] 実行した順
        self.errors = []
        self.pairs = []

    # ── p4 の呼び出し ─────────────────────────────────────────────
    def _run(self, it, args, items, batch=0):
        """args を items（引数ファイル）に対して実行。(標準出力, 全出力)。"""
        if not items:
            return "", ""
        from core.integrations.base import run
        root = it["root"]
        g, tmp = self.prov._xfile(items)
        try:
            _rc, out, err = run([self.prov.p4] + self.prov.conn_args_for(root) + g
                                + (["-b", str(batch)] if batch else []) + args,
                                cwd=root if os.path.isdir(root) else None, timeout=self.timeout)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return out or "", (out or "") + (err or "")

    def _err(self, out, what):
        msg = " ".join((out or "").split())[:300] or what
        self.errors.append(msg)
        _log("NG %s: %s" % (what, msg))

    def _root(self, d):
        name = client_for(self.prov, d)
        for _k, n, r in (self.prov._all_clients() or []) if name else []:
            if n == name:
                return str(r)
        return ""

    @staticmethod
    def _to_client(path, root):
        """root の下の表記に直す（リンク越しでもよい。最後の要素は辿らない）。外なら ""。"""
        from core.save_target_guard import map_to_root
        if not root:
            return ""
        path = os.path.normpath(path)
        if _under(path, root):
            return path
        d = map_to_root(os.path.dirname(path), root)
        return os.path.join(os.path.normpath(d), os.path.basename(path)) if d else ""

    # ── 操作の前 ───────────────────────────────────────────────────
    def capture(self, paths):
        """paths（フォルダならその下も）のうち、自分が開いているファイルを控える。"""
        from core.file_operations import _is_reparse_dir
        by_root = {}
        for p in paths:
            if os.path.islink(p) or _is_reparse_dir(p):
                continue               # リンク自体の操作。リンク先のファイルは変わらない
            root = self._root(os.path.dirname(p))
            top = self._to_client(p, root)
            if top:
                by_root.setdefault(root, []).append((os.path.normpath(p), top, os.path.isdir(p)))
        for root, tops in by_root.items():
            files = {_nc(t): (p, t) for p, t, is_dir in tops if not is_dir}
            dirs = [(p, t) for p, t, is_dir in tops if is_dir]
            out, _all = self._run({"root": root}, ["-ztag", "fstat", "-Ro", "-T",
                                  "depotFile,clientFile,action,change,movedFile"],
                                  [esc(t) + ("/..." if is_dir else "") for _p, t, is_dir in tops])
            seen = set()
            for b in _blocks(out):
                c = b.get("clientFile")
                if not c or b.get("action") not in _OPEN or _nc(c) in seen:
                    continue
                if "\ufffd" in c:       # 文字コードの違いで名前が読めない → 触らない
                    _log("skip (name not decodable): %r" % c)
                    continue
                hit = files.get(_nc(c)) or next((x for x in dirs if _under(c, x[1])), None)
                if hit is None:
                    continue
                seen.add(_nc(c))
                p, top = hit
                c = os.path.normpath(c)
                self.items.append({"client": c, "local": p + c[len(os.path.normpath(top)):],
                                   "root": root, "action": b["action"],
                                   "depot": b.get("depotFile", ""),
                                   "change": b.get("change", "default"),
                                   "moved": b.get("movedFile", ""), "new": "", "tgt": None})
        return self

    # ── 操作の後 ───────────────────────────────────────────────────
    def apply(self, pairs):
        """pairs = [(元, 先 or None)]（行った順）。実際に動いた／消えた分だけ記録する。"""
        self.pairs = list(pairs)
        self.done, self.errors = [], []
        moves, gone = [], []
        for it in self.items:
            cur, hit = it["local"], False
            for s, t in self.pairs:
                if cur is not None and _under(cur, s):
                    hit = True
                    cur = None if t is None else \
                        os.path.normpath(t) + os.path.normpath(cur)[len(os.path.normpath(s)):]
            if not hit:
                continue
            it["tgt"] = None
            it["new"] = self._to_client(cur, it["root"]) if cur else ""
            if not it["new"]:
                gone.append(it)
            elif it["new"] != it["client"]:
                moves.append(it)
        gone += self._move(moves)
        self._forget([it for it in gone if not os.path.lexists(it["local"])])
        _log("apply items=%d done=%d errors=%d" % (len(self.items), len(self.done), len(self.errors)))
        return not self.errors

    @staticmethod
    def _by(items, *keys):
        g = {}
        for it in items:
            g.setdefault(tuple(it[k] for k in keys), []).append(it)
        return g.values()

    def _move(self, items):
        """move -k（まとめて。残りは 1 件ずつ）。«旧を削除» で表すべき物を返す。"""
        left = []
        for grp in self._by(items, "root"):
            args = [a for it in grp for a in (esc(it["client"]), esc(it["new"]))]
            out, _all = self._run(grp[0], ["-ztag", "move", "-k"], args, 2)
            bs = [b for b in _blocks(out) if b.get("path")]
            ok, full = {_nc(b["path"]) for b in bs}, len(bs) == len(grp)
            for it in grp:
                if full or _nc(it["new"]) in ok:
                    self.done.append(("move", it))
                    continue
                _o, msg = self._run(it, ["move", "-k"], [esc(it["client"]), esc(it["new"])], 2)
                low = msg.lower()
                if "moved from" in low:
                    self.done.append(("move", it))
                elif _nc(it["new"]) == _nc(it["client"]):
                    pass       # 大文字・小文字だけの違い。区別しないサーバーでは記録は不要
                elif any(m in low for m in _CANT_MOVE):
                    if self._take_over(it):
                        left.append(it)
                else:
                    self._err(msg, "move")
        return left

    def _take_over(self, it):
        """move できない先を使える状態にする。先が «削除» 予定なら編集中に戻す。"""
        out, _all = self._run(it, ["-ztag", "fstat", "-T",
                                   "clientFile,action,haveRev,movedFile,headAction"], [esc(it["new"])])
        b = (_blocks(out) or [{}])[0]
        act = b.get("action", "")
        if act not in ("delete", "move/delete"):
            if b and not act and "haveRev" not in b:
                # 手元に取っていないファイルと同じ名前（サーバーにだけある）
                self._err("%s: already in depot, not synced" % os.path.basename(it["new"]), "move")
                return False
            return True                # 編集中（上書き）／ワークスペースの外
        new = esc(it["new"])
        partner = b.get("movedFile", "") if act == "move/delete" else ""
        # 名前変更の組は «先» を revert すると両方まとめて解ける（«元» の側では解けない）
        self._run(it, ["revert", "-k"], [partner or new])
        _o, msg = self._run(it, ["edit", "-k"] + self._c(it), [new])
        if "opened for edit" not in msg.lower():
            self._err(msg, "edit")
            return False
        if partner:                    # 以前の名前変更の «元» だった → 先は «追加» になる
            _o, msg = self._run(it, ["add"] + self._c(it), [partner])
            if "opened for add" not in msg.lower():
                self._err(msg, "add")
        it["tgt"] = (act, partner)
        self.done.append(("target", it))
        return True

    @staticmethod
    def _c(it):
        return ["-c", it["change"]] if it["change"] not in ("", "default") else []

    def _old(self, it):
        """サーバーにある元のファイル（追加しただけなら ""）。"""
        return {"edit": esc(it["client"]), "move/add": it["moved"]}.get(it["action"], "")

    def _forget(self, items):
        """手元から無くなった物を «削除» にする。"""
        for grp in self._by(items, "root", "change"):
            out, msg = self._run(grp[0], ["-ztag", "revert", "-k"], [esc(i["client"]) for i in grp])
            cleared = {b.get("depotFile", "").lower() for b in _blocks(out)}
            ok = [i for i in grp if i["depot"].lower() in cleared]
            if len(ok) != len(grp):
                self._err(msg, "revert")
            olds = [self._old(i) for i in ok if self._old(i)]
            out, msg = self._run(grp[0], ["-ztag", "delete", "-k"] + self._c(grp[0]), olds)
            if sum(b.get("action") == "delete" for b in _blocks(out)) != len(olds):
                self._err(msg, "delete")
            self.done += [("delete", i) for i in ok]

    # ── 取り消し・やり直し ─────────────────────────────────────────
    def undo(self):
        self.errors = []
        done, self.done = list(reversed(self.done)), []
        i = 0
        while i < len(done):
            kind, j = done[i][0], i
            while j < len(done) and done[j][0] == kind:
                j += 1
            grp = [it for _k, it in done[i:j]]
            {"move": self._undo_move, "delete": self._undo_delete,
             "target": self._undo_target}[kind](grp)
            i = j
        _log("undo items=%d errors=%d" % (len(done), len(self.errors)))
        return not self.errors

    def _undo_move(self, items):
        for grp in self._by(items, "root"):
            args = [a for it in grp for a in (esc(it["new"]), esc(it["client"]))]
            out, _all = self._run(grp[0], ["-ztag", "move", "-k"], args, 2)
            bs = [b for b in _blocks(out) if b.get("path")]
            ok, full = {_nc(b["path"]) for b in bs}, len(bs) == len(grp)
            for it in grp:
                if full or _nc(it["client"]) in ok:
                    continue
                _o, msg = self._run(it, ["move", "-k"], [esc(it["new"]), esc(it["client"])], 2)
                if "moved from" not in msg.lower():
                    self._err(msg, "move")

    def _undo_delete(self, items):
        for grp in self._by(items, "root", "change"):
            olds = [self._old(i) for i in grp if self._old(i)]
            self._run(grp[0], ["revert", "-k"], olds)
            out, msg = self._run(grp[0], ["-ztag", "edit", "-k"] + self._c(grp[0]), olds)
            if sum(b.get("action") == "edit" for b in _blocks(out)) != len(olds):
                self._err(msg, "edit")
            adds = [i["client"] for i in grp if i["action"] == "add"]
            out, msg = self._run(grp[0], ["-ztag", "add", "-f"] + self._c(grp[0]), adds)
            if sum(b.get("action") == "add" for b in _blocks(out)) != len(adds):
                self._err(msg, "add")
            for it in grp:
                if it["action"] == "move/add":
                    _o, msg = self._run(it, ["move", "-k"], [it["moved"], esc(it["client"])], 2)
                    if "moved from" not in msg.lower():
                        self._err(msg, "move")

    def _undo_target(self, items):
        for it in items:
            act, partner = it["tgt"]
            new = esc(it["new"])
            if partner:
                self._run(it, ["revert", "-k"], [partner])
                _o, msg = self._run(it, ["move", "-k"], [new, partner], 2)
                ok = "moved from" in msg.lower()
            else:
                self._run(it, ["revert", "-k"], [new])
                _o, msg = self._run(it, ["delete", "-k"] + self._c(it), [new])
                ok = "opened for delete" in msg.lower()
            if not ok:
                self._err(msg, act)

    def redo(self):
        return self.apply(self.pairs)

    # ── 画面側から ─────────────────────────────────────────────────
    def dirs(self):
        res = set()
        for it in self.items:
            res.add(os.path.dirname(it["local"]))
        for _s, t in self.pairs:
            if t:
                res.add(os.path.dirname(t))
        return res

    def submit(self, what, *a):
        """apply / undo / redo を列に入れて、すぐ戻る。失敗だけ知らせる。"""
        def _go():
            try:
                getattr(self, what)(*a)
            except Exception as e:
                self.errors.append(str(e))
                _swallow(e, "core/p4_record.py submit")
            self._report()
        return _QUEUE.submit(_go)

    def _report(self):
        try:
            if self.errors:
                from core.i18n import tr
                self.prov.report(False, tr(
                    "ファイルの変更は済みましたが、Perforce への記録に失敗しました（%d 件）。",
                    "The files were changed, but recording it in Perforce failed (%d).")
                    % len(self.errors) + "\n" + self.errors[0])
            from core.integrations import get_manager
            for d in list(self.dirs())[:20]:
                get_manager().request_status(d, force=True)
        except Exception as _e:
            _swallow(_e, "core/p4_record.py _report")


def capture(prov, paths):
    """操作の前の状態を控える（別スレッドで呼ぶ）。記録する物が無ければ None。"""
    rec = P4Record(prov)
    _QUEUE.submit(rec.capture, list(paths)).result()
    return rec if rec.items else None


def follow(op, what):
    """Undo / Redo の後に、同じ操作の Perforce の記録も戻す／やり直す。"""
    rec = getattr(op, "p4", None)
    if rec is not None:
        rec.submit(what)
