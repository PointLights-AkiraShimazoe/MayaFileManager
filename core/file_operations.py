"""
File Operations
===============
All file I/O helpers used by the browser panel.
Operations run synchronously here; callers should use QThread for UI.

FBX import/export wrappers exist for both standalone (FBX SDK via fbx module)
and inside-Maya (maya.cmds.file) contexts.
"""
from core.diag import swallow as _swallow  # r112
from core.i18n import tr
from core.copy_progress import copy_file, watch as _watch_bytes  # r165

import contextlib
import os
import re
import shutil
import subprocess
import platform
from pathlib import Path
from typing import Callable, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Basic operations
# ---------------------------------------------------------------------------

class FileOperationError(Exception):
    pass


class OperationCancelled(Exception):
    """進捗コールバックが «もう止めて» と言う時に投げる印（r146）。

    これを FileOperationError に包んではいけない。包むと «キャンセル» が
    «失敗» として扱われ、エラーダイアログが出てしまう。UI 側の
    BrowserPanel._OpCancelled はこれを継承している。"""


# ── 進捗を «中身の数» で刻む（r146、ユーザー報告 2026-10-14）────────────
#
#   「複製や移動時に、フォルダ移動の場合でも、中身の数で進捗を出さないと、
#     0%が急に100%になって終わるだけで、進捗バーの意味をなしていません。」
#
# r145 までは «選んだ項目の数» を分母にしていた。フォルダを 1 つ選べば
# 分母は 1 なので、中に 3,000 ファイルあっても «0% → 100%» の 2 コマしか
# 出ない。数えてから刻む。
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_reparse_dir(path: str) -> bool:
    """ジャンクション・シンボリックリンク等（リパースポイント）か。lstat だけ＝辿らない。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    return os.path.islink(path)


def _real(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except OSError:
        return os.path.normcase(os.path.abspath(path))


def _loops_back(path: str, chain) -> bool:
    """リンク（ジャンクション）の行き先が、今たどっている途中のフォルダ
    （自分の祖先）か、その下にあるか。辿ると無限に続くので辿らない（r158）。"""
    if not _is_reparse_dir(path):
        return False
    tgt = _real(path)
    for a in chain:
        if tgt == a or tgt.startswith(a.rstrip("\\/") + os.sep):
            return True
    return False


class _CountTick:
    """数えている途中の知らせ（r158）。progress_cb(数えた件数, 0) を 0.2 秒ごとに
    呼ぶ。呼び出し側はキャンセルなら例外を投げる＝数えている最中でも止められる。"""

    INTERVAL = 0.2      # 一瞬で数え終わる時は知らせない（従来どおりの進捗だけ）

    def __init__(self, cb):
        import time as _t
        self._t = _t
        self.cb = cb
        self.n = 0
        self.last = _t.monotonic()

    def add(self, k: int = 1):
        self.n += k
        if self.cb:
            now = self._t.monotonic()
            if now - self.last >= self.INTERVAL:
                self.last = now
                self.cb(self.n, 0)


def count_entries(paths, progress_cb=None) -> int:
    """paths の «中身も含めた» 件数（フォルダ自身も 1 件として数える）。

    r158（ユーザー報告 2026-12-21「2 つ選んで Ctrl+C → 貼り付けで、進捗の画面のまま
    動かない」）: os.walk は Windows のジャンクションを «リンクではない» とみなして
    中へ入る。行き先が自分の祖先だと際限なく潜り続け、数え終わらない（その間は
    進捗も出ず、キャンセルも効かなかった）。自分の祖先へ戻るリンクには入らず、
    数えている途中も progress_cb(件数, 0) で知らせる（キャンセルできる）。"""
    tick = _CountTick(progress_cb)
    for p in paths or []:
        try:
            pp = str(p)
            if os.path.isdir(pp) and not os.path.islink(pp):
                tick.add()                               # フォルダ自身
                stack = [(pp, (_real(pp),))]
                while stack:
                    d, chain = stack.pop()
                    try:
                        with os.scandir(d) as it:
                            entries = list(it)
                    except OSError:
                        continue
                    for e in entries:
                        tick.add()
                        try:
                            is_dir = e.is_dir(follow_symlinks=True)
                        except OSError:
                            is_dir = False
                        if is_dir and not _loops_back(e.path, chain):
                            stack.append((e.path, chain + (_real(e.path),)))
            else:
                tick.add()
        except OperationCancelled:
            raise
        except OSError:
            tick.add()      # 数えられないものは 1 件として扱う（止めない）
    return max(1, tick.n)


class _Progress:
    """進捗の «今どこまで» を持つ。cb(i, total) を呼ぶだけの薄い入れ物。"""

    def __init__(self, cb, total):
        self.cb = cb
        self.total = max(1, int(total))
        self.i = 0

    def tick(self, step: int = 1):
        self.i += int(step)
        if self.cb:
            self.cb(min(self.i, self.total), self.total)


def _copy_tree_progress(src: str, dest: str, tick, _chain=None):
    """shutil.copytree 相当。**1 件ごとに tick() を呼ぶ**（r146）。

    copytree をそのまま使うと、中で何千ファイル写していても進捗が出ず、
    キャンセルも «フォルダ 1 つ終わるまで» 効かない。自前で歩く。
    r158: 自分の祖先へ戻るジャンクションは辿らない（count_entries と同じ。辿ると
    写し続けて終わらない）。"""
    chain = tuple(_chain or ()) + (_real(src),)
    os.makedirs(dest, exist_ok=True)
    tick()
    try:
        names = sorted(os.listdir(src))
    except OSError:
        names = []
    for name in names:
        s = os.path.join(src, name)
        d = os.path.join(dest, name)
        if os.path.isdir(s):
            # フォルダへのリンク（ジャンクション・シンボリックリンク）は中身を写す
            # （Explorer と同じ）。ただし自分の祖先へ戻るものは辿らない。
            # 以前はシンボリックリンクのフォルダを copy2 に渡して失敗していた。
            if _loops_back(s, chain):
                continue
            _copy_tree_progress(s, d, tick, chain)
        else:
            copy_file(s, d)
            tick()
    try:
        shutil.copystat(src, dest)
    except OSError:
        pass


def _move_path(src: str, dest: str):
    """shutil.move（別ドライブへの写しは «何 MB» を知らせる。r165）。写している途中の
    キャンセルでは元が丸ごと残っているので、書きかけの写し先だけを片付ける。"""
    try:
        shutil.move(src, dest, copy_function=copy_file)
    except OperationCancelled:
        if os.path.isdir(src) and os.path.isdir(dest) and not os.path.islink(dest):
            _rmtree_force(dest)
        raise


def copy_items(src_paths: List[str], dst_dir: str,
               progress_cb: Optional[Callable[[int, int], None]] = None,
               results: Optional[List[str]] = None,
               conflict_cb: Optional[Callable[[str, str], str]] = None,
               pairs: Optional[list] = None,
               replace_cb: Optional[Callable[[str], bool]] = None) -> List[str]:
    """
    Copy files/directories to dst_dir.
    Returns list of destination paths.
    progress_cb(i, total) は各項目の完了後に呼ばれる（例外を投げれば中断＝
    キャンセル。その時点までの完了分は results に残る。r62）。
    results: 呼び出し側が渡すと部分完了分をそこへ積む（キャンセル時の Undo 用）。

    r158（ユーザー報告 2026-12-21「D&D でコピー先に同名ファイルがあって、上書きを
    選んだのに、別名でコピーされました」）: 以前は衝突を **常に連番リネーム** にしており、
    ダイアログで選んだ «上書き» «スキップ» を無視していた。move_items と同じく
    conflict_cb(src, dest) で決める（None なら従来どおり連番）。
      * 自分自身の上へのコピー（同じフォルダへのコピー）は «上書き» でも連番
        （自分を消してから自分を写すことはできない）
      * フォルダ同士の «上書き» は統合（同名ファイルだけ置き換え。Explorer と同じ）
    pairs を渡すと «実際に作った» (元, 先) を積む（Undo の CopyOp 用。統合では
    ファイル・新しく作ったフォルダ単位なので、Undo で既存のフォルダを消さない）。
    replace_cb(path) は «置き換える既存» を消す前に呼ぶ（作業ごみ箱へ退避して Undo で
    戻せるようにするため）。True を返せば退避済み。"""
    dst = Path(dst_dir)
    if not dst.exists():
        raise FileOperationError(f"Destination does not exist: {dst_dir}")

    results = results if results is not None else []
    pairs = pairs if pairs is not None else []
    # r158: フォルダを «自分の中» へコピーすると、写した物をまた写して終わらない
    # （Explorer もここは断る）。始める前に断る。
    dreal = _real(str(dst))
    for p in src_paths:
        if os.path.isdir(p) and not os.path.islink(p):
            sreal = _real(p)
            if dreal == sreal or dreal.startswith(sreal.rstrip("\\/") + os.sep):
                raise FileOperationError(
                    tr("フォルダを自分の中へはコピーできません: %s", "Cannot copy a folder into itself: %s") % os.path.basename(p))
    # r146: 分母は «中身も含めた件数»（フォルダ 1 つでも中身の数だけ刻む）
    counted = [0]

    def _count_cb(n, _z):
        if progress_cb:
            progress_cb(counted[0] + n, 0)
    counts = []
    for p in src_paths:
        c = count_entries([p], _count_cb)
        counts.append(c)
        counted[0] += c
    prog = _Progress(progress_cb, sum(counts) or 1)
    if progress_cb:
        progress_cb(0, prog.total)
    for i, src_str in enumerate(src_paths):
        src = Path(src_str)
        naive = dst / src.name
        mine = counts[i] if i < len(counts) else 1
        replaced = False
        try:
            if naive.exists() or naive.is_symlink():
                if _same_path(src, naive):
                    how = CONFLICT_RENAME           # 自分自身の上へは写せない
                else:
                    how = conflict_cb(str(src), str(naive)) if conflict_cb else CONFLICT_RENAME
                if how == CONFLICT_SKIP:
                    prog.tick(mine)
                    continue
                if how == CONFLICT_OVERWRITE:
                    if src.is_dir() and not src.is_symlink() and naive.is_dir() \
                            and not naive.is_symlink():
                        before = prog.i
                        _merge_copy(src, naive, pairs, prog.tick, replace_cb)
                        results.append(str(naive))
                        if prog.i - before < mine:
                            prog.tick(mine - (prog.i - before))
                        continue
                    _replace_existing(naive, replace_cb)
                    replaced = True
                    dest = naive
                else:
                    dest = _unique_dest(naive)
            else:
                dest = naive
            with _restore_on_fail(dest, replaced, replace_cb):
                if src.is_dir() and not src.is_symlink():
                    _copy_tree_progress(str(src), str(dest), prog.tick)
                else:
                    copy_file(str(src), str(dest))
            # 記録を先に積む（tick はキャンセルで例外を投げる。後に積むと «上書きしたのに
            # 取り消せない» 物ができる。r160）
            results.append(str(dest))
            pairs.append((str(src), str(dest)))
            if not (src.is_dir() and not src.is_symlink()):
                prog.tick()
        except OperationCancelled:
            raise                      # キャンセルは «失敗» ではない
        except Exception as e:
            raise _op_error("copy", src, e) from e

    return results


def _same_path(a: Path, b: Path) -> bool:
    """同じ実体か（大文字小文字・区切りの違いを含めて）。"""
    try:
        if os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b))):
            return True
        return os.path.samefile(str(a), str(b))
    except OSError:
        return False


def _replace_existing(target: Path, replace_cb=None):
    """«上書き» で置き換える既存を取り除く（r158）。

    replace_cb があれば先に渡す（退避 → Undo で戻せる）。使用中で移せないファイルは
    写しだけ取ってその場に残る＝続くコピーが中身を上書きする（r160）。"""
    if replace_cb is not None:
        replace_cb(str(target))
        return
    _clear_readonly(str(target))
    if target.is_dir() and not target.is_symlink():
        _rmtree_force(str(target))
    else:
        target.unlink()


@contextlib.contextmanager
def _restore_on_fail(target, replaced: bool, replace_cb, src=None):
    """上書きの途中で失敗・中止したら、退避した既存をその場で戻す（r160。«消えた» を
    絶対に残さない）。src を渡した時（移動）は、元が残っている時だけ書きかけを捨てる。"""
    try:
        yield
    except BaseException:
        fn = getattr(replace_cb, "restore", None)
        if replaced and fn is not None:
            intact = src is None or (os.path.isfile(str(src)) and not os.path.isdir(str(target)))
            try:
                with _watch_bytes(None):       # 戻す間はキャンセルで止めない（r165）
                    fn(str(target), src_intact=intact)
            except Exception as _e:
                _swallow(_e, "core/file_operations.py _restore_on_fail")
        raise


def overwrite_targets(pairs) -> List[str]:
    """(元, 先) の «上書き» で中身が置き換わる既存ファイルの一覧（r162。読み取り専用の
    確認用）。フォルダ同士は統合なので、同じ名前のファイルだけ。別スレッドで呼ぶ。"""
    out = []

    def _all(d):
        for cur, _dirs, files in os.walk(d):
            out.extend(os.path.join(cur, f) for f in files)

    def _walk(s_, t, chain):
        if not os.path.lexists(t):
            return
        if not os.path.isdir(t):
            out.append(t)
        elif not os.path.isdir(s_):
            _all(t)                     # ファイルでフォルダを置き換える
        else:
            chain = chain + (_real(s_),)
            try:
                names = os.listdir(s_)
            except OSError:
                return
            for n in names:
                c = os.path.join(s_, n)
                if os.path.isdir(c) and _loops_back(c, chain):
                    continue
                _walk(c, os.path.join(t, n), chain)
    for s_, t in pairs:
        _walk(str(s_), str(t), ())
    return out


def _why(e: BaseException) -> str:
    """失敗の理由を一言で（詳細はログ）。"""
    code = getattr(e, "winerror", None)
    no = getattr(e, "errno", None)
    if code in (32, 33):
        return tr("他のアプリが使用中です", "In use by another app")
    if code == 5 or no in (1, 13):
        return tr("アクセスできません", "Access denied")
    if code in (39, 112) or no == 28:
        return tr("空き容量が足りません", "Not enough disk space")
    if code in (2, 3) or no == 2:
        return tr("見つかりません", "Not found")
    return getattr(e, "strerror", None) or str(e)


def _op_error(kind: str, src, e: BaseException) -> "FileOperationError":
    head = (tr("コピーできませんでした: %s", "Could not copy: %s") if kind == "copy"
            else tr("移動できませんでした: %s", "Could not move: %s")) % Path(src).name
    try:
        from core.undo_stack import _log
        _log("%s FAILED: %s: %r" % (kind, src, e))
    except Exception as _e:
        _swallow(_e, "core/file_operations.py _op_error")
    return FileOperationError("%s\n%s" % (head, _why(e)))


def _merge_copy(src: Path, dst: Path, pairs: list, tick=None, replace_cb=None):
    """フォルダ同士の «上書き» コピー ＝ 統合（r158。_merge_move のコピー版）。
    src の中身を dst へ写し、同名は置き換える。作ったものは pairs に (元, 先)。"""
    if tick:
        tick()
    for entry in sorted(src.iterdir(), key=lambda e: e.name):
        target = dst / entry.name
        if entry.is_dir() and not entry.is_symlink():
            if target.is_dir() and not target.is_symlink():
                _merge_copy(entry, target, pairs, tick, replace_cb)
                continue
            replaced = target.exists() or target.is_symlink()
            if replaced:
                _replace_existing(target, replace_cb)
            with _restore_on_fail(target, replaced, replace_cb):
                _copy_tree_progress(str(entry), str(target), tick or (lambda *a: None))
            pairs.append((str(entry), str(target)))
        else:
            replaced = target.exists() or target.is_symlink()
            if replaced:
                _replace_existing(target, replace_cb)
            with _restore_on_fail(target, replaced, replace_cb):
                copy_file(str(entry), str(target))
            pairs.append((str(entry), str(target)))
            if tick:
                tick()


# 名前が衝突した時の解決方法（conflict_cb の戻り値。r87）
CONFLICT_RENAME = "rename"        # 連番を付けて別名で置く（従来の既定）
CONFLICT_OVERWRITE = "overwrite"  # 既存を置き換える（フォルダ同士は中身を統合）
CONFLICT_SKIP = "skip"            # その項目は何もしない


def _merge_move(src: Path, dst: Path, pairs: list, tick=None, replace_cb=None):
    """フォルダ同士の «上書き» ＝ Explorer と同じ «統合»（r87）。
    src の中身を dst へ移し、ファイル名が衝突したら置き換える。
    移動できたものは pairs に (元, 先) で積む（Undo 用）。"""
    dst.mkdir(parents=True, exist_ok=True)
    if tick:
        tick()
    for entry in list(src.iterdir()):
        target = dst / entry.name
        if entry.is_dir() and not entry.is_symlink():
            if (target.exists() or target.is_symlink()) and not (
                    target.is_dir() and not target.is_symlink()):
                _replace_existing(target, replace_cb)      # 同名のファイル → フォルダで置き換え
            _merge_move(entry, target, pairs, tick, replace_cb)
        else:
            replaced = target.exists() or target.is_symlink()
            if replaced:
                _replace_existing(target, replace_cb)
            with _restore_on_fail(target, replaced, replace_cb, src=entry):
                _move_path(str(entry), str(target))
            pairs.append((str(entry), str(target)))
            if tick:
                tick()
    try:
        src.rmdir()          # 中身を出し切っていれば消える
    except OSError:
        pass


def place_tree(stage_root: str, dest_dir: str,
               conflict_cb: Optional[Callable[[str, str], str]] = None,
               pairs: Optional[list] = None,
               replace_cb: Optional[Callable[[str], bool]] = None) -> List[str]:
    """一時フォルダに出した物を dest_dir へ «統合» で置く（r159、解凍の同名対策）。

    フォルダは統合、同じ名前のファイルは conflict_cb(置く物, 既にある物) の決定
    （上書き／名前を変えて／スキップ。None なら連番）に従う。上書きで置き換える既存は
    replace_cb で退避してから（Undo で戻せるように）。
    pairs には «新しく作った» (元, 先) を積む（新しいフォルダはフォルダ単位、既存の
    フォルダの中はファイル単位。Undo で既存のフォルダを消さないため）。"""
    pairs = pairs if pairs is not None else []
    made = []
    os.makedirs(dest_dir, exist_ok=True)

    def walk(sdir, tdir):
        for name in sorted(os.listdir(sdir)):
            s_ = os.path.join(sdir, name)
            t = os.path.join(tdir, name)
            replaced = False
            if os.path.isdir(s_) and not os.path.islink(s_):
                if os.path.isdir(t) and not os.path.islink(t):
                    walk(s_, t)                      # 既存のフォルダ → 中へ統合
                    continue
                if os.path.lexists(t):
                    how = conflict_cb(s_, t) if conflict_cb else CONFLICT_RENAME
                    if how == CONFLICT_SKIP:
                        continue
                    if how == CONFLICT_OVERWRITE:
                        _replace_existing(Path(t), replace_cb)
                        replaced = True
                    else:
                        t = str(_unique_dest(Path(t)))
                with _restore_on_fail(t, replaced, replace_cb, src=s_):
                    shutil.move(s_, t)
                pairs.append((s_, t))
                for cur, _d, files in os.walk(t):
                    made.extend(os.path.join(cur, f) for f in files)
                continue
            if os.path.lexists(t):
                how = conflict_cb(s_, t) if conflict_cb else CONFLICT_RENAME
                if how == CONFLICT_SKIP:
                    continue
                if how == CONFLICT_OVERWRITE:
                    _replace_existing(Path(t), replace_cb)
                    replaced = True
                else:
                    t = str(_unique_dest(Path(t)))
            with _restore_on_fail(t, replaced, replace_cb, src=s_):
                shutil.move(s_, t)
            pairs.append((s_, t))
            made.append(t)

    walk(stage_root, dest_dir)
    return made


def place_top(stage_root: str, dest_dir: str, decisions: dict,
              pairs: list, replace_cb=None) -> List[str]:
    """一時フォルダに出した物を «一番上の項目ごと» の決定で dest_dir へ置く（r161、解凍用）。

    ユーザー指示 2026-12-22「別名解凍は、トップフォルダの名前が変わって解凍されてほしい。
    誰も、同名フォルダの中のファイルが実はリネームされて増えるとは思わない」:
      名前を変えて … 一番上のフォルダ（ファイル）の名前だけを変える。中の名前は変えない
      上書き       … フォルダは統合し、同じ名前のファイルを置き換える（D&D と同じ）
      スキップ     … その項目は置かない
    decisions: {os.path.normcase(一時フォルダ側のパス): 決定}。無ければ «名前を変えて»。"""
    made = []

    def _files(t):
        if os.path.isdir(t) and not os.path.islink(t):
            return [os.path.join(c, f) for c, _d, fs in os.walk(t) for f in fs]
        return [t]

    for name in sorted(os.listdir(stage_root)):
        s_ = os.path.join(stage_root, name)
        t = os.path.join(dest_dir, name)
        replaced = False
        if os.path.lexists(t):
            how = decisions.get(os.path.normcase(s_), CONFLICT_RENAME)
            if how == CONFLICT_SKIP:
                continue
            if how == CONFLICT_OVERWRITE:
                if os.path.isdir(s_) and os.path.isdir(t):
                    made += place_tree(s_, t, conflict_cb=lambda *_a: CONFLICT_OVERWRITE,
                                       pairs=pairs, replace_cb=replace_cb)
                    continue
                _replace_existing(Path(t), replace_cb)
                replaced = True
            else:
                t = str(_unique_dest(Path(t)))
        with _restore_on_fail(t, replaced, replace_cb, src=s_):
            shutil.move(s_, t)
        pairs.append((s_, t))
        made += _files(t)
    return made


def move_items(src_paths: List[str], dst_dir: str,
               progress_cb: Optional[Callable[[int, int], None]] = None,
               results: Optional[List[str]] = None,
               conflict_cb: Optional[Callable[[str, str], str]] = None,
               pairs: Optional[list] = None,
               replace_cb: Optional[Callable[[str], bool]] = None) -> List[str]:
    """Move files/directories to dst_dir. Returns destination paths.
    progress_cb / results は copy_items と同じ。

    conflict_cb(src, dest) は «同名が既にある» 時に呼ばれ、
    CONFLICT_RENAME / CONFLICT_OVERWRITE / CONFLICT_SKIP のいずれかを返す
    （None を渡すと従来どおり常に連番リネーム。r87）。
    pairs を渡すと (元パス, 移動後パス) を積む（Undo の MoveOp 用）。"""
    dst = Path(dst_dir)
    if not dst.exists():
        raise FileOperationError(f"Destination does not exist: {dst_dir}")

    results = results if results is not None else []
    pairs = pairs if pairs is not None else []
    # r146: 分母は «中身も含めた件数»。同じドライブの中の移動は一瞬で
    # 終わる（名前の付け替えなので中身は動かない）ので、その項目の分を
    # まとめて進める。別ドライブへの移動や «統合» は 1 件ずつ刻む。
    counted = [0]

    def _count_cb(n, _z):
        if progress_cb:
            progress_cb(counted[0] + n, 0)
    counts = []
    for p in src_paths:
        c = count_entries([p], _count_cb)
        counts.append(c)
        counted[0] += c
    prog = _Progress(progress_cb, sum(counts) or 1)
    if progress_cb:
        progress_cb(0, prog.total)
    for i, src_str in enumerate(src_paths):
        src = Path(src_str)
        naive = dst / src.name
        mine = counts[i] if i < len(counts) else 1
        replaced = False
        try:
            if naive.exists() or naive.is_symlink():
                if _same_path(src, naive):
                    # r158: 自分自身と同じ場所への移動は何もしない（«上書き» で
                    # 自分を消してしまわない）
                    prog.tick(mine)
                    continue
                how = conflict_cb(str(src), str(naive)) if conflict_cb else CONFLICT_RENAME
                if how == CONFLICT_SKIP:
                    prog.tick(mine)
                    continue
                if how == CONFLICT_OVERWRITE:
                    if src.is_dir() and not src.is_symlink() and naive.is_dir() \
                            and not naive.is_symlink():
                        # フォルダ同士は統合（1 件ずつ刻める）
                        before = prog.i
                        _merge_move(src, naive, pairs, prog.tick, replace_cb)
                        results.append(str(naive))
                        if prog.i - before < mine:
                            prog.tick(mine - (prog.i - before))
                        continue
                    _replace_existing(naive, replace_cb)
                    replaced = True
                    dest = naive
                else:
                    dest = _unique_dest(naive)
            else:
                dest = naive
            with _restore_on_fail(dest, replaced, replace_cb, src=src):
                _move_path(str(src), str(dest))
            results.append(str(dest))
            pairs.append((str(src), str(dest)))
            prog.tick(mine)
        except OperationCancelled:
            raise                      # キャンセルは «失敗» ではない
        except Exception as e:
            raise _op_error("move", src, e) from e

    return results


def default_copy_name(path: str, taken=None) -> str:
    """複製の既定名 «元名_Copy»（拡張子は保持）。同名があれば _Copy2, _Copy3…（r67）。"""
    p = Path(path)
    is_dir = p.is_dir()
    stem, suffix = (p.name, "") if is_dir else (p.stem, p.suffix)
    taken = set(taken or [])
    n = 1
    while True:
        cand = f"{stem}_Copy{'' if n == 1 else n}{suffix}"
        full = p.parent / cand
        if cand not in taken and not full.exists():
            return cand
        n += 1


def apply_replace_name(name: str, search: str, replace: str) -> str:
    """Search/Replace モードの新名（拡張子も含めた単純置換。search 空なら不変）。"""
    return name.replace(search, replace) if search else name


def duplicate_items(specs, progress_cb=None, results=None,
                    rename_inside=None) -> List[str]:
    """複製（r67）。specs: [(src, dst_path), ...]（dst は同じ親フォルダ内の新名）。
    rename_inside: (search, replace) を渡すと、複製した «フォルダの中身» にも
    再帰的に同じ置換を適用して改名する。results に完了分を積む（キャンセル時の
    Undo 用）。戻り値は複製先パスのリスト。"""
    results = results if results is not None else []
    # r146: 複製もフォルダの中身の数で刻む（0% → 100% にしない）
    prog = _Progress(progress_cb, count_entries([a for a, _b in specs]))
    if progress_cb:
        progress_cb(0, prog.total)
    for src, dst in specs:
        s, d = Path(src), Path(dst)
        if d.exists():
            raise FileOperationError(tr("既に存在します: %s", "Already exists: %s") % d)
        try:
            if s.is_dir() and not s.is_symlink():
                _copy_tree_progress(str(s), str(d), prog.tick)
                if rename_inside and rename_inside[0]:
                    _rename_tree(str(d), rename_inside[0], rename_inside[1])
            else:
                copy_file(str(s), str(d))
                prog.tick()
            results.append(str(d))
        except (FileOperationError, OperationCancelled):
            raise
        except Exception as e:
            raise FileOperationError(tr("複製に失敗: %s → %s", "Could not duplicate: %s → %s") % (s, e)) from e
    return results


def _rename_tree(root: str, search: str, replace: str):
    """root 配下の全ファイル/フォルダ名に置換を適用（深い方から改名して親の
    改名で子のパスが無効にならないようにする）。"""
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for n in filenames + dirnames:
            new = apply_replace_name(n, search, replace)
            if new != n:
                src = os.path.join(dirpath, n)
                dst = os.path.join(dirpath, new)
                if not os.path.exists(dst):
                    os.rename(src, dst)


def _clear_readonly(path: str):
    """読み取り専用属性を外す（Perforce/SVN が同期ファイルに付ける。
    Windows では read-only のファイルは unlink/rmtree が PermissionError になる）。"""
    import stat
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _rmtree_force(path: str):
    """read-only を外しながら削除する rmtree。"""
    import stat

    def _retry(func, p, _exc):
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        func(p)
    import sys
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry)          # onerror は 3.12 で非推奨
    else:
        shutil.rmtree(path, onerror=_retry)


def _delete_reason(e: Exception) -> str:
    """失敗理由を人が読める短文に（ダイアログ表示用）。"""
    if isinstance(e, PermissionError):
        return tr("アクセス拒否（Maya 等で開いている／権限なし）", "access denied (open in Maya etc., or no permission)")
    if isinstance(e, OSError) and getattr(e, "winerror", None) == 32:
        return tr("他のプロセスが使用中", "in use by another process")
    return str(e) or e.__class__.__name__


def delete_items(paths: List[str], use_trash: bool = True) -> List[str]:
    """
    Delete files/directories.
    When use_trash=True, attempt to send to OS trash (requires 'send2trash').
    Returns list of "path — reason" strings for items that were NOT deleted.
    r61: 読み取り専用（Perforce/SVN 同期ファイル）は属性を外してから削除する。
    失敗理由を返す（従来は path だけで「なぜ」が分からなかった）。
    """
    failed = []
    for path_str in paths:
        p = Path(path_str)
        if not p.exists():
            continue
        try:
            if use_trash:
                try:
                    import send2trash
                    _clear_readonly(str(p))
                    send2trash.send2trash(str(p))
                    continue
                except ImportError:
                    pass  # Fall through to permanent delete
            if p.is_dir():
                _rmtree_force(str(p))
            else:
                _clear_readonly(str(p))
                p.unlink()
        except Exception as e:
            print(f"[FileOps] Cannot delete {p}: {e}")
            failed.append("%s — %s" % (path_str, _delete_reason(e)))
    return failed


# ---------------------------------------------------------------------------
# Batch rename
# ---------------------------------------------------------------------------

class RenameRule:
    """
    Describes a batch rename operation.

    Modes
    -----
    "replace"    : find → replace (supports regex)
    "prefix"     : prepend prefix to name (before extension)
    "suffix"     : append suffix to name (before extension)
    "sequence"   : replace counter token {n} with zero-padded sequence
    "regex"      : full regex pattern → replacement (with group references)
    """

    def __init__(self, mode: str = "replace", **kwargs):
        self.mode = mode
        self.params = kwargs

    def apply(self, name: str, index: int = 0) -> str:
        stem = Path(name).stem
        ext = Path(name).suffix

        if self.mode == "replace":
            find = self.params.get("find", "")
            repl = self.params.get("replace", "")
            new_stem = stem.replace(find, repl)

        elif self.mode == "prefix":
            new_stem = self.params.get("prefix", "") + stem

        elif self.mode == "suffix":
            new_stem = stem + self.params.get("suffix", "")

        elif self.mode == "sequence":
            pad = self.params.get("pad", 3)
            start = self.params.get("start", 1)
            token = self.params.get("token", "{n}")
            new_stem = stem.replace(token, str(start + index).zfill(pad))

        elif self.mode == "regex":
            pattern = self.params.get("pattern", "")
            replacement = self.params.get("replacement", "")
            new_stem = re.sub(pattern, replacement, stem)

        else:
            new_stem = stem

        return new_stem + ext


def batch_rename(paths: List[str], rule: RenameRule,
                 dry_run: bool = False) -> List[Tuple[str, str, Optional[str]]]:
    """
    Apply RenameRule to a list of file/dir paths.
    Returns list of (old_path, new_path, error_str_or_None).
    When dry_run=True, computes new names but doesn't rename.
    """
    results = []
    for i, old_path_str in enumerate(paths):
        old_path = Path(old_path_str)
        new_name = rule.apply(old_path.name, index=i)
        new_path = old_path.parent / new_name

        if dry_run:
            results.append((old_path_str, str(new_path), None))
            continue

        try:
            if new_path.exists() and new_path != old_path:
                raise FileOperationError(f"Target already exists: {new_path}")
            old_path.rename(new_path)
            results.append((old_path_str, str(new_path), None))
        except Exception as e:
            results.append((old_path_str, str(new_path), str(e)))

    return results


# ---------------------------------------------------------------------------
# Auto-naming
# ---------------------------------------------------------------------------

AUTO_NAME_COUNTER_FILE = ".mfm_seq"

# テンプレートで使えるトークン（UI のヒントと «唯一の出所» を揃える。r119d）
AUTO_NAME_TOKENS = [
    ("{seq}", "連番（1, 2, 3 …）", "Sequence number (1, 2, 3, ...)"),
    ("{seq:04d}", "連番をゼロ埋め（0001）。桁数は 04 の部分で変える",
     "Zero-padded sequence (0001); change the padding in 04"),
    ("{desc}", "説明（保存時に入力した文字）", "Description typed at save time"),
    ("{name}", "元のファイル名（拡張子なし）", "Original file name without extension"),
    ("{folder}", "保存先フォルダの名前", "Name of the destination folder"),
    ("{date}", "日付 20261002", "Date as 20261002"),
    ("{user}", "Windows のユーザー名", "Windows user name"),
]

_SEQ_RE = _re_for_auto = None


def _auto_name_re():
    """{seq:04d} のような «書式つき連番» を拾う正規表現（遅延生成）。"""
    global _SEQ_RE
    if _SEQ_RE is None:
        import re
        _SEQ_RE = re.compile(r"\{seq(?::0?(\d+)d)?\}")
    return _SEQ_RE


def find_auto_name_rule(directory: str, rules: dict):
    """directory に効くルールを返す (ルールのディレクトリ, ルール)。無ければ (None, None)。

    r119d: 以前は directory.startswith(rule_dir) だったので
    `/projects/CHR` のルールが `/projects/CHRX` にも効いてしまった。
    区切りを見て «そのフォルダか、その配下» だけに限定し、
    複数一致した時は **より深いルールを優先**する（具体的な指定が勝つ）。
    """
    if not directory or not rules:
        return None, None
    target = os.path.normcase(os.path.normpath(directory))
    best_dir, best_rule, best_len = None, None, -1
    for rule_dir, rule in (rules or {}).items():
        if not rule_dir:
            continue
        base = os.path.normcase(os.path.normpath(rule_dir))
        if target == base or target.startswith(base.rstrip(os.sep) + os.sep):
            if len(base) > best_len:
                best_dir, best_rule, best_len = rule_dir, rule, len(base)
    return best_dir, best_rule


def _counter_path(directory: str, rule: dict) -> str:
    return os.path.join(directory,
                        rule.get("counter_file") or AUTO_NAME_COUNTER_FILE)


def peek_auto_seq(directory: str, rule: dict) -> int:
    """次に使う連番。カウンタファイルが無ければ開始番号。"""
    try:
        start = int(rule.get("seq_start", 1))
    except (TypeError, ValueError):
        start = 1
    p = _counter_path(directory, rule)
    try:
        with open(p, "r", encoding="utf-8") as f:
            return int((f.read() or "").strip())
    except (OSError, ValueError):
        return start


def commit_auto_seq(directory: str, rule: dict, used_seq: int) -> bool:
    """使った連番を記録して «次» を指しておく。

    提案しただけでは進めない（取り消したのに番号が飛ぶのを防ぐ）。
    実際に保存できた時だけ呼ぶこと。"""
    p = _counter_path(directory, rule)
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(int(used_seq) + 1))
        return True
    except (OSError, ValueError) as _e:
        _swallow(_e, "core/file_operations.py commit_auto_seq")
        return False


def expand_auto_name(template: str, seq: int, directory: str = "",
                     desc: str = "", name: str = "") -> str:
    """テンプレートを展開する。未知のトークンはそのまま残す。"""
    import datetime
    out = _auto_name_re().sub(
        lambda m: str(seq).zfill(int(m.group(1))) if m.group(1) else str(seq),
        str(template or ""))
    out = out.replace("{desc}", desc or "")
    out = out.replace("{name}", name or "")
    out = out.replace("{folder}", os.path.basename(
        os.path.normpath(directory)) if directory else "")
    out = out.replace("{date}", datetime.date.today().strftime("%Y%m%d"))
    out = out.replace("{user}", os.environ.get("USERNAME")
                      or os.environ.get("USER") or "")
    # 空トークンで "__" のように連続した区切りが残るのを畳む
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip(" _-")


def apply_auto_name(directory: str, rules: dict, desc: str = "",
                    name: str = "") -> str:
    """directory に効くルールで «次のファイル名» を作る。無ければ空文字。

    **番号は進めない**（提案するだけ）。確定したら commit_auto_seq を呼ぶ。
    """
    rule_dir, rule = find_auto_name_rule(directory, rules)
    if not rule:
        return ""
    seq = peek_auto_seq(directory, rule)
    return expand_auto_name(rule.get("template", "{seq:04d}"), seq,
                            directory=directory, desc=desc, name=name)


# ---------------------------------------------------------------------------
# Open with associated application
# ---------------------------------------------------------------------------

def normalize_for_shell(path: str) -> str:
    """シェルへ渡す前のパス正規化（r143）。

    ブラウザ内部のパスは `_safe_file_path` が組み立てており、
    Windows でも **`/` 区切り** で返ってくる（I/O を避けるための自前連結）。
    そのままシェルへ渡すと、開くことは開けるが «フォルダの文脈» を
    誤るアプリがある。"""
    if not path:
        return path
    try:
        return os.path.normpath(os.path.abspath(path))
    except Exception:
        return path


class external_app:
    """外のアプリを起動する間だけ、配布版（exe）が自分用に足した環境変数を外す
    （r154、実機 2026-11-24「Failed to remove temporary directory: …\\_MEIxxxx」）。

    ダブルクリック等で既定のアプリを開くと、そのアプリは Manager の環境変数を
    引き継ぐ。配布版では PATH の先頭と QT_PLUGIN_PATH が Manager の展開先
    （%TEMP%\\_MEIxxxx）を指しているため、Qt を使うアプリは Manager 同梱の別版の
    Qt を読み込み得る（動作がおかしくなる・Manager を閉じても展開先が消せない）。
    ShellExecute には環境を渡せないので、呼ぶ間だけこのプロセスの環境から外す。
    Maya / Blender の起動と同じ判断（core.maya_version.strip_frozen_env）を使う。
    «DLL を探す場所» も同じ間だけ既定に戻す（core/child_launch.py、2026-12-26）。"""

    def __enter__(self):
        import sys
        from core.child_launch import external_launch
        self._saved = None
        self._dll = external_launch()
        self._dll.__enter__()
        if not getattr(sys, "frozen", False):
            return self
        try:
            from core.maya_version import strip_frozen_env
            self._saved = dict(os.environ)
            new = strip_frozen_env(dict(os.environ))
            for k in list(os.environ):
                if k not in new:
                    del os.environ[k]
            for k, v in new.items():
                if os.environ.get(k) != v:
                    os.environ[k] = v
        except Exception as _e:
            _swallow(_e, "core/file_operations.py external_app")
        return self

    def __exit__(self, *_a):
        self._dll.__exit__(None, None, None)
        if self._saved is None:
            return False
        try:
            for k in list(os.environ):
                if k not in self._saved:
                    del os.environ[k]
            for k, v in self._saved.items():
                if os.environ.get(k) != v:
                    os.environ[k] = v
        except Exception as _e:
            _swallow(_e, "core/file_operations.py external_app restore")
        return False


def _windows_shell_open(path: str) -> bool:
    """Windows: シェルの既定動作を **アイテムに対して** 実行する（r143）。

    os.startfile() は ShellExecuteW に «文字列のパス» を渡すだけなので、
    受け取るアプリには «この 1 ファイル» しか渡らない。エクスプローラーは
    アイテム ID リスト（PIDL）付きで起動するため、アプリ側が «親フォルダ» を
    たどれる——これがフォトで左右キーの送りが効くか否かの差になる
    （ユーザー報告 2026-10-08: manager から開くと送れない、エクスプローラーからは送れる）。

    SEE_MASK_INVOKEIDLIST を付けると、ShellExecuteEx がパスから PIDL を作って
    既定動作をアイテムに対して呼ぶ。あわせて親フォルダを lpDirectory に渡す。
    成功したら True。失敗したら False（呼び出し元が os.startfile へ落とす）。"""
    try:
        import ctypes
        from ctypes import wintypes

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("fMask", ctypes.c_ulong),
                ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR),
                ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int),
                ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR),
                ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD),
                ("hIconOrMonitor", wintypes.HANDLE),
                ("hProcess", wintypes.HANDLE),
            ]

        SEE_MASK_INVOKEIDLIST = 0x0000000C
        SEE_MASK_NOASYNC = 0x00000100
        SW_SHOWNORMAL = 1

        sei = SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(sei)
        sei.fMask = SEE_MASK_INVOKEIDLIST | SEE_MASK_NOASYNC
        sei.lpVerb = None                 # 既定動作（エクスプローラーのダブルクリックと同じ）
        sei.lpFile = path
        sei.nShow = SW_SHOWNORMAL
        d = os.path.dirname(path)
        sei.lpDirectory = d if d and os.path.isdir(d) else None
        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
        shell32.ShellExecuteExW.restype = wintypes.BOOL
        return bool(shell32.ShellExecuteExW(ctypes.byref(sei)))
    except Exception:
        return False


def open_with_default_app(path: str):
    """Open file/folder with the OS default application."""
    system = platform.system()
    path = normalize_for_shell(path)
    try:
        with external_app():                 # r154: 開くアプリに Manager の展開先を渡さない
            if system == "Windows":
                if not _windows_shell_open(path):
                    os.startfile(path)    # 最後の退避路
            elif system == "Darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
    except Exception as e:
        raise FileOperationError(f"Cannot open {path}: {e}") from e


def resolve_windows_shortcut(path: str) -> Optional[str]:
    """
    Windowsの .lnk ショートカット / .url を解決し、参照先のローカルパスを返す。
    解決できない（ショートカットでない・Web URL・破損）場合は None。

    symlink/ジャンクションは os.readlink で別途処理しているため、ここでは
    「ファイル実体を持つショートカット」(.lnk / .url) を対象にする。
    """
    if not path:
        return None
    low = path.lower()

    # --- .url (INI形式) : URL=file:///... のみローカルパスとして解決 ---
    if low.endswith(".url"):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.lower().startswith("url="):
                        url = line[4:].strip()
                        if url.lower().startswith("file:"):
                            from urllib.parse import urlparse, unquote
                            p = unquote(urlparse(url).path)
                            # file:///C:/... → /C:/... の先頭スラッシュを除去
                            if re.match(r"^/[A-Za-z]:", p):
                                p = p[1:]
                            return os.path.normpath(p)
                        return None
        except OSError:
            return None
        return None

    if not low.endswith(".lnk"):
        return None

    # --- 1) pywin32 (Maya同梱が多い・最も確実) ---
    try:
        import win32com.client  # type: ignore
        shell = win32com.client.Dispatch("WScript.Shell")
        sc = shell.CreateShortcut(path)
        tgt = sc.Targetpath
        if tgt:
            return os.path.normpath(tgt)
    except Exception as _e:
        _swallow(_e, "core/file_operations.py:466 resolve_windows_shortcut")

    # --- 2) 依存なしのバイナリ解析 (MS-SHLLINK LinkInfo.LocalBasePath) ---
    try:
        return _parse_lnk_target(path)
    except Exception:
        return None


def _parse_lnk_target(path: str) -> Optional[str]:
    """
    .lnk バイナリを解析し、LinkInfo 構造の LocalBasePath を取り出す。
    依存ライブラリ無しの簡易パーサ（ローカルファイル参照のショートカット向け）。
    参照: [MS-SHLLINK]
    """
    import struct
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 76:
        return None
    # ShellLinkHeader の HeaderSize は 0x0000004C 固定
    if struct.unpack_from("<I", data, 0)[0] != 0x0000004C:
        return None
    link_flags = struct.unpack_from("<I", data, 20)[0]
    HAS_LINK_TARGET_IDLIST = 0x00000001
    HAS_LINK_INFO = 0x00000002

    off = 76  # ヘッダ直後
    if link_flags & HAS_LINK_TARGET_IDLIST:
        if off + 2 > len(data):
            return None
        idlist_size = struct.unpack_from("<H", data, off)[0]
        off += 2 + idlist_size  # IDList を読み飛ばす

    if not (link_flags & HAS_LINK_INFO):
        return None
    if off + 4 > len(data):
        return None
    li_start = off
    li_size = struct.unpack_from("<I", data, li_start)[0]
    if li_size < 28 or li_start + li_size > len(data):
        return None
    li_flags = struct.unpack_from("<I", data, li_start + 8)[0]
    VOLUME_ID_AND_LOCAL_BASE_PATH = 0x00000001
    if not (li_flags & VOLUME_ID_AND_LOCAL_BASE_PATH):
        return None
    local_base_off = struct.unpack_from("<I", data, li_start + 16)[0]
    abs_off = li_start + local_base_off
    if abs_off >= li_start + li_size:
        return None
    # ヌル終端 ANSI 文字列
    end = data.index(b"\x00", abs_off)
    base = data[abs_off:end]
    # 末尾に CommonPathSuffix が続く場合があるが、LocalBasePath 単体でフォルダ参照は足りる
    suffix_off = struct.unpack_from("<I", data, li_start + 24)[0] if li_size >= 28 else 0
    suffix = b""
    if suffix_off and (li_start + suffix_off) < li_start + li_size:
        s2 = li_start + suffix_off
        try:
            e2 = data.index(b"\x00", s2)
            suffix = data[s2:e2]
        except ValueError:
            suffix = b""
    target = base + suffix
    try:
        decoded = target.decode("mbcs")  # Windows ANSI
    except (LookupError, UnicodeDecodeError):
        decoded = target.decode("latin-1", errors="ignore")
    decoded = decoded.strip()
    return os.path.normpath(decoded) if decoded else None


def reveal_in_explorer(path: str):
    """エクスプローラー（Finder / ファイルマネージャ）でその場所を開く。

    r146（ユーザー報告 2026-10-11「エクスプローラーで開くも効きません」）:

    * ``["explorer", "/select,", str(p)]`` は **間違い**。subprocess は
      引数を空白で繋ぐので実際には ``explorer /select, C:\path`` となり、
      エクスプローラーはカンマの後の空白で切ってしまい «ドキュメント» が
      開くだけで終わる（何も起きないように見える）。正しくは
      ``/select,"C:\path"`` と **1 つの引数** にする。
    * 存在しない時に黙って return していたので «押しても無反応» だった。
      親フォルダが生きていればそこを開き、それも無ければ理由を投げる。
    """
    system = platform.system()
    p = Path(path)
    select = p.exists()
    if not select:
        # 消えた直後・クラウドの実体なし等。親だけでも開く方が親切。
        if not p.parent.exists():
            raise FileOperationError(
                "Cannot reveal %s: path not found" % path)
    try:
        with external_app():                 # r154: エクスプローラーにも展開先を渡さない
            if system == "Windows":
                target = os.path.normpath(str(p if select else p.parent))
                # ドライブ直下（D:\）のように末尾が \ だと、"D:\" の \" が
                # エスケープ扱いになって引用が壊れる。重ねて逃がす。
                if target.endswith("\\"):
                    target += "\\"
                if select:
                    # 1 引数として渡す（リストにすると空白が入って壊れる）
                    subprocess.Popen('explorer /select,"%s"' % target, env=_child_env_fo())
                else:
                    subprocess.Popen('explorer "%s"' % target, env=_child_env_fo())
            elif system == "Darwin":
                if select:
                    subprocess.Popen(["open", "-R", str(p)])
                else:
                    subprocess.Popen(["open", str(p.parent)])
            else:
                subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
    except Exception as e:
        raise FileOperationError(f"Cannot reveal {path}: {e}") from e


# ---------------------------------------------------------------------------
# FBX helpers
# ---------------------------------------------------------------------------

def fbx_import_maya(file_path: str, **kwargs):
    """Import FBX inside Maya using maya.cmds."""
    try:
        import maya.cmds as cmds
        cmds.loadPlugin("fbxmaya", quiet=True)
        cmds.file(file_path, i=True, type="FBX", ignoreVersion=True,
                  mergeNamespacesOnClash=False, **kwargs)
    except ImportError:
        raise FileOperationError("FBX import requires an active Maya session.")


def fbx_export_maya(file_path: str, selection_only: bool = True, **kwargs):
    """Export FBX inside Maya using maya.cmds."""
    try:
        import maya.cmds as cmds
        cmds.loadPlugin("fbxmaya", quiet=True)
        if selection_only:
            cmds.file(file_path, force=True, type="FBX export",
                      exportSelected=True, **kwargs)
        else:
            cmds.file(file_path, force=True, type="FBX export",
                      exportAll=True, **kwargs)
    except ImportError:
        raise FileOperationError("FBX export requires an active Maya session.")


# ---------------------------------------------------------------------------
# Thumbnail helpers
# ---------------------------------------------------------------------------

THUMBNAIL_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff",
                        ".bmp", ".gif", ".webp", ".exr", ".hdr"}

MAYA_EXTENSIONS = {".ma", ".mb"}
FBX_EXTENSIONS = {".fbx"}
# DCC 間で共通に扱える交換形式（r65）
INTERCHANGE_EXTENSIONS = {".fbx", ".obj", ".abc", ".usd", ".usda", ".usdc", ".usdz"}
SCENE_EXTENSIONS = MAYA_EXTENSIONS | INTERCHANGE_EXTENSIONS
# Blender（r65）: ネイティブ .blend ＋ 交換形式 ＋ glTF/STL/PLY
BLENDER_EXTENSIONS = {".blend"}
BLENDER_IMPORT_EXTENSIONS = BLENDER_EXTENSIONS | INTERCHANGE_EXTENSIONS | {".gltf", ".glb", ".stl", ".ply"}
# Maya 側でインポート可能な形式（開けるのは .ma/.mb のみ）
MAYA_IMPORT_EXTENSIONS = MAYA_EXTENSIONS | INTERCHANGE_EXTENSIONS


def dcc_for_path(path: str, default: str = "maya") -> str:
    """ファイル形式から送り先 DCC を決める（r65）。
    .blend → blender / .ma .mb → maya / 共通形式 → default（選択中の DCC）。"""
    ext = os.path.splitext(path or "")[1].lower()
    if ext in BLENDER_EXTENSIONS:
        return "blender"
    if ext in MAYA_EXTENSIONS:
        return "maya"
    if ext in BLENDER_IMPORT_EXTENSIONS and ext not in MAYA_IMPORT_EXTENSIONS:
        return "blender"     # glTF/STL/PLY は Blender のみ
    return default


def get_file_type_category(path: str) -> str:
    """Return a broad category string for the given file path."""
    ext = Path(path).suffix.lower()
    if ext in MAYA_EXTENSIONS:
        return "maya"
    if ext in FBX_EXTENSIONS:
        return "fbx"
    if ext in SCENE_EXTENSIONS:
        return "3d"
    if ext in THUMBNAIL_EXTENSIONS:
        return "image"
    if ext in {".py", ".mel"}:
        return "script"
    if ext in {".txt", ".md", ".json", ".xml", ".yaml"}:
        return "text"
    if ext in {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".zst", ".tzst", ".cab"}:
        return "archive"
    return "generic"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _unique_dest(path: Path) -> Path:
    """If path already exists, append _1, _2 ... until unique."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def list_drives() -> List[str]:
    """Return available drive roots (Windows: C:\\, D:\\; Unix: /)."""
    system = platform.system()
    if system == "Windows":
        import string
        return [f"{d}:\\" for d in string.ascii_uppercase
                if Path(f"{d}:\\").exists()]
    else:
        return ["/"]


def get_directory_size(path: str) -> int:
    """Return total size in bytes (walks recursively). Slow for large trees."""
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def format_size(size_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


# ---------------------------------------------------------------------------
# リネーム（r98）: Windows の「アクセスが拒否されました」対策つき
# ---------------------------------------------------------------------------

WIN_ACCESS_DENIED = 5
WIN_SHARING_VIOLATION = 32


def _shell_rename(src: str, dst: str) -> bool:
    """Windows シェルのリネーム（SHFileOperationW / FO_RENAME）。
    OneDrive のプレースホルダ等、os.rename が拒否される場面で通ることがある。
    Windows 以外・失敗時は False。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND),
                        ("wFunc", wintypes.UINT),
                        ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR),
                        ("fFlags", ctypes.c_uint16),
                        ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", wintypes.LPVOID),
                        ("lpszProgressTitle", wintypes.LPCWSTR)]

        FO_RENAME = 4
        FOF_SILENT = 0x0004
        FOF_NOCONFIRMATION = 0x0010
        FOF_NOERRORUI = 0x0400
        op = SHFILEOPSTRUCTW()
        op.wFunc = FO_RENAME
        op.pFrom = src + "\0\0"
        op.pTo = dst + "\0\0"
        op.fFlags = FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOERRORUI
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return rc == 0 and not op.fAnyOperationsAborted and os.path.lexists(dst)
    except Exception:
        return False


def is_case_only_rename(src: str, dst: str) -> bool:
    """同じ項目の «大文字小文字だけ» の付け替えか（r146）。

    ユーザー報告 2026-10-16「リネームの際、大文字小文字が区別されず同名と
    されるのを解消して」: Windows のファイルシステムは大文字小文字を区別
    しないので、abc.ma → Abc.ma は os.path.lexists(新) が True になり
    «同名がある» と弾いていた。自分自身への付け替えは同名扱いにしない
    （os.rename はそのまま通る）。"""
    try:
        if src == dst:
            return False
        return os.path.normcase(os.path.normpath(src)) == \
            os.path.normcase(os.path.normpath(dst))
    except Exception:
        return False


def rename_path(src: str, dst: str, release_cb=None, attempts: int = 4,
                delay: float = 0.15):
    """src を dst へリネームする。成功なら (True, None)、失敗なら (False, 例外)。

    Windows でフォルダのリネームが [WinError 5] / [WinError 32] で失敗するのは、
    そのフォルダのハンドルを誰かが握っている時（OneDrive の同期、シェル拡張、
    QFileSystemModel の監視スレッド等）。一時的なことが多いので、
    release_cb() で自前の監視を外してから間を置いて再試行し、最後に
    Windows シェルのリネームへフォールバックする。
    """
    import time as _t
    last = None
    for i in range(max(1, attempts)):
        try:
            os.rename(src, dst)
            return True, None
        except OSError as e:
            last = e
            werr = getattr(e, "winerror", None)
            if werr not in (WIN_ACCESS_DENIED, WIN_SHARING_VIOLATION) and \
                    os.name == "nt":
                return False, e             # 権限以外（同名・不正文字等）は即返す
            if callable(release_cb):
                # release_cb(attempt) … 回を追うごとに «強く» 手放してもらう
                try:
                    release_cb(i + 1)
                except TypeError:
                    try:
                        release_cb()
                    except Exception as _e:
                        _swallow(_e, "core/file_operations.py:761 rename_path")
                except Exception as _e:
                    _swallow(_e, "core/file_operations.py:763 rename_path")
            _t.sleep(delay * (i + 1))
    if _shell_rename(src, dst):
        return True, None
    return False, last


# ---------------------------------------------------------------------------
# 読み取り専用属性（r124）
# ---------------------------------------------------------------------------
# Windows では os.chmod が «読み取り専用属性» だけを変える（他のモードビットは
# 無視される）。POSIX では所有者の書き込みビットを落とす／立てる。
# Perforce 同期のファイルは読み取り専用で降りてくるため、プロパティ窓から
# «その場で» 外せるようにする（ユーザー指示 2026-10-06）。
def is_read_only(path: str) -> bool:
    """path が読み取り専用か。判定できない時は False。"""
    import stat as _stat
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return not bool(mode & _stat.S_IWRITE)


def set_read_only(path: str, on: bool) -> Tuple[bool, Optional[Exception]]:
    """読み取り専用属性を付ける/外す。戻り値 (成功, 例外)。"""
    import stat as _stat
    try:
        mode = os.stat(path).st_mode
    except OSError as e:
        return False, e
    try:
        if on:
            os.chmod(path, mode & ~(_stat.S_IWRITE | _stat.S_IWGRP | _stat.S_IWOTH))
        else:
            os.chmod(path, mode | _stat.S_IWRITE)
    except OSError as e:
        return False, e
    return True, None


def _child_env_fo():
    """子プロセスへ渡す環境変数（配布版の展開先 _MEIxxxx を渡さない。2026-12-16）。"""
    import os as _os
    env = dict(_os.environ)
    try:
        from core.maya_version import strip_frozen_env
        return strip_frozen_env(env)
    except Exception:
        return env
