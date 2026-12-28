# -*- coding: utf-8 -*-
"""
ファイル操作の Undo / Redo（r62、Explorer 相当）
=================================================

対象: 名前変更 / 移動（切り取り→貼り付け、移動ダイアログ）/ コピー（貼り付け、
コピーダイアログ）/ 削除。

削除の可逆化
------------
OS のごみ箱からの復元は Windows シェル COM が必要で mayapy/EXE の両方で確実に
動かせないため、削除は «同一ボリューム内の作業ごみ箱» `<volume>\\.mfm_trash\\<id>\\`
へ移動（=高速な rename）して記録し、Undo はそこから元の場所へ戻す。
記録がスタックから消える時（上限超過・Redo 分岐の破棄・アプリ終了）に初めて
OS のごみ箱へ送る（recycle()）。作業ごみ箱へ移せない場合（ルートが書けない等）は
直接ごみ箱送りにし、その削除は Undo 不可として扱う。

スレッド: 全て UI スレッドから同期呼び出し（既存の file_operations と同じ方針）。
"""
from core.diag import swallow as _swallow  # r112
from core.i18n import tr

import os
import shutil
import uuid
from typing import List, Optional

from core.copy_progress import copy_file  # r165

TRASH_DIRNAME = ".mfm_trash"
MAX_ENTRIES = 50


# ---------------------------------------------------------------------------
# ごみ箱送り（OS）
# ---------------------------------------------------------------------------

def recycle(paths: List[str]) -> List[str]:
    """OS のごみ箱へ送る。戻り値: 失敗したパス。
    Windows: SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO)。他: send2trash があれば
    それ、無ければ恒久削除（最後の手段）。"""
    paths = [p for p in paths if p and os.path.lexists(p)]
    if not paths:
        return []
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]
            FO_DELETE = 3
            FOF_SILENT = 0x0004
            FOF_NOCONFIRMATION = 0x0010
            FOF_ALLOWUNDO = 0x0040
            FOF_NOERRORUI = 0x0400
            op = SHFILEOPSTRUCTW()
            op.wFunc = FO_DELETE
            # 二重 NUL 終端のリスト
            op.pFrom = "\0".join(os.path.normpath(p) for p in paths) + "\0\0"
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
            rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
            if rc == 0 and not op.fAnyOperationsAborted:
                return []
            return [p for p in paths if os.path.lexists(p)]
        except Exception as _e:
            _swallow(_e, "core/undo_stack.py:71 recycle")
    try:
        import send2trash
        failed = []
        for p in paths:
            try:
                send2trash.send2trash(p)
            except Exception:
                failed.append(p)
        return failed
    except ImportError:
        pass
    failed = []
    for p in paths:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
        except OSError:
            failed.append(p)
    return failed


def _volume_root(path: str) -> str:
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    if drive:
        return drive + os.sep
    return os.sep


def _clear_readonly(path: str):
    import stat
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 操作
# ---------------------------------------------------------------------------

class UndoError(Exception):
    pass


class _Op:
    # 表示名。言語を切り替えた後も今の言語で出るよう、作る時に固めず毎回組み立てる
    label = ""

    def undo(self):
        raise NotImplementedError

    def redo(self):
        raise NotImplementedError

    def dispose(self):
        """スタックから消える時の後始末（削除の作業ごみ箱 → OS ごみ箱）。"""
        pass


# r159（ユーザー報告 2026-12-22「上書きの Undo でファイルが消えた」）:
# 書いた直後のファイルは、ウイルス対策・検索インデックス・Perforce 等が数百ミリ秒〜
# 数秒つかむことがある（WinError 32 «別のプロセスが使用中» / 5 «アクセス拒否»）。
# 1 回で諦めると Undo が途中で止まり、«片方だけ戻った» 状態になっていた。
# 一時的な «使用中» は待って取り直す。
_BUSY_WINERRORS = (5, 32, 33)


def _is_busy(e: BaseException) -> bool:
    return isinstance(e, PermissionError) or getattr(e, "winerror", None) in _BUSY_WINERRORS


def _retry(fn, *a, wait: float = 6.0):
    import time
    delay, t0 = 0.05, time.monotonic()
    while True:
        try:
            return fn(*a)
        except OSError as e:
            if not _is_busy(e) or time.monotonic() - t0 > wait:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def _log(msg: str):
    """Undo / Redo の一手ずつを fileops のログへ（後から «何が起きたか» を追える）。"""
    try:
        from core.log_dir import user_log_dir
        import time
        with open(os.path.join(user_log_dir(), "mfm_fileops.log"), "a", encoding="utf-8") as f:
            f.write("[%s pid=%d] undo: %s\n" % (time.strftime("%m-%d %H:%M:%S"), os.getpid(), msg))
    except Exception as _e:
        _swallow(_e, "core/undo_stack.py _log")


def _rmtree(path: str):
    def _on(f, p, _e):
        _clear_readonly(p)
        f(p)
    shutil.rmtree(path, onerror=_on)


def _move_across(src: str, dst: str):
    """別ボリュームへの移動: 全部写し終えてから元を消す（読み取り専用も消せる）。"""
    if os.path.isdir(src) and not os.path.islink(src):
        shutil.copytree(src, dst, copy_function=copy_file)
        _rmtree(src)
    else:
        copy_file(src, dst, follow_symlinks=False)
        _clear_readonly(src)
        _retry(os.unlink, src)


def _move(src: str, dst: str, wait: float = 6.0):
    if not os.path.isdir(src):
        _clear_readonly(src)     # フォルダに当てると POSIX では中に入れなくなる
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        _retry(os.rename, src, dst, wait=wait)
    except OSError as e:
        if getattr(e, "winerror", None) == 17 or getattr(e, "errno", None) == 18:
            _move_across(src, dst)         # 別ボリューム
        else:
            raise


def _safe_rename(src: str, dst: str):
    if not os.path.lexists(src):
        if os.path.lexists(dst):
            return          # 既に目的の状態（部分失敗からの再実行を許す）
        raise UndoError(tr("元のファイルが見つかりません: %s", "The original file was not found: %s") % src)
    if os.path.lexists(dst):
        raise UndoError(tr("移動先に同名の項目が既にあります: %s", "An item with the same name is already there: %s") % dst)
    _move(src, dst)


class RenameOp(_Op):
    def __init__(self, old_path: str, new_path: str):
        self.old = old_path
        self.new = new_path

    @property
    def label(self):
        return tr("名前変更: %s → %s", "Rename: %s → %s") % (
            os.path.basename(self.old), os.path.basename(self.new))

    def undo(self):
        _safe_rename(self.new, self.old)

    def redo(self):
        _safe_rename(self.old, self.new)


class MoveOp(_Op):
    """pairs: [(元パス, 移動後パス), ...]"""

    def __init__(self, pairs):
        self.pairs = list(pairs)
        self._n = len(self.pairs)

    @property
    def label(self):
        return tr("移動: %d 件", "Move: %d item(s)") % self._n

    def undo(self):
        errs = []
        for src, dst in reversed(self.pairs):
            try:
                _safe_rename(dst, src)
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))

    def redo(self):
        errs = []
        for src, dst in self.pairs:
            try:
                _safe_rename(src, dst)
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))


class CopyOp(_Op):
    """pairs: [(コピー元, コピー先), ...]。

    r159: Undo は «コピー先を消す» ではなく «作業ごみ箱へ退避» にした。以前は恒久削除で、
    一部が使用中で消せないと途中で止まり、上書きの取り消しと組み合わさると «元にも
    戻らず、コピーも消えた» 状態があり得た。Redo は退避したものを戻す（無ければ再コピー）。"""

    def __init__(self, pairs):
        self.pairs = list(pairs)
        self._n = len(self.pairs)
        self._stash = {}          # コピー先 → 作業ごみ箱内のパス
        self._trash_dirs = set()

    @property
    def label(self):
        return tr("コピー: %d 件", "Copy: %d item(s)") % self._n

    def _stash_path(self, dst: str) -> str:
        d = make_stash_dir(dst)
        self._trash_dirs.add(d)
        return os.path.join(d, os.path.basename(dst.rstrip("/\\")))

    def undo(self):
        errs = []
        for _src, dst in reversed(self.pairs):
            if not os.path.lexists(dst):
                continue                      # 既に戻してある（再実行）
            try:
                tp = self._stash_path(dst)
                _move(dst, tp)
                self._stash[dst] = tp
                _log("copy-undo: %s -> %s" % (dst, tp))
            except Exception as e:
                errs.append("%s: %s" % (dst, e))
        if errs:
            raise UndoError("\n".join(errs))

    def redo(self):
        errs = []
        for src, dst in self.pairs:
            try:
                tp = self._stash.get(dst)
                if tp and os.path.lexists(tp):
                    if os.path.lexists(dst):
                        raise UndoError(tr("既に存在します: %s", "Already exists: %s") % dst)
                    _move(tp, dst)
                    self._stash.pop(dst, None)
                    _log("copy-redo(stash): %s -> %s" % (tp, dst))
                    continue
                if os.path.lexists(dst):
                    continue                  # 既にやり直してある（再実行）
                if os.path.isdir(src):
                    shutil.copytree(src, dst, copy_function=copy_file)
                else:
                    copy_file(src, dst)
                _log("copy-redo(copy): %s -> %s" % (src, dst))
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))

    def dispose(self):
        for d in list(self._trash_dirs):
            try:
                if os.path.isdir(d):
                    if os.listdir(d):
                        recycle([d])
                    else:
                        os.rmdir(d)
            except OSError:
                pass


class DeleteOp(_Op):
    """pairs: [(元パス, 作業ごみ箱内パス), ...]、trash_dir: 作業ごみ箱の個別フォルダ"""

    def __init__(self, pairs, trash_dir: str):
        self.pairs = list(pairs)
        self.trash_dir = trash_dir
        self._n = len(self.pairs)

    @property
    def label(self):
        return tr("削除: %d 件", "Delete: %d item(s)") % self._n

    def undo(self):
        errs = []
        for orig, trashed in self.pairs:
            try:
                _safe_rename(trashed, orig)
                _log("delete-undo: %s -> %s" % (trashed, orig))
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))

    def redo(self):
        errs = []
        for orig, trashed in self.pairs:
            try:
                _safe_rename(orig, trashed)
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))

    def dispose(self):
        # 作業ごみ箱の個別フォルダごと OS のごみ箱へ（中身が無ければ消すだけ）
        try:
            if os.path.isdir(self.trash_dir):
                if os.listdir(self.trash_dir):
                    recycle([self.trash_dir])
                else:
                    os.rmdir(self.trash_dir)
        except OSError:
            pass


class ReplaceOp(_Op):
    """«上書き» を伴うコピー／移動（r158）。

    main … 本体の CopyOp / MoveOp。backups … 置き換える前に作業ごみ箱へ退避した
    既存の DeleteOp の並び。Undo は «本体を戻す → 退避した既存を元へ戻す»、
    Redo は «既存をもう一度退避 → 本体をやり直す»。"""

    def __init__(self, main: _Op, backups):
        self.main = main
        self.backups = [b for b in (backups or []) if b is not None]
        self._n = sum(len(getattr(b, "pairs", [])) for b in self.backups)

    @property
    def label(self):
        return tr("%s（上書き %d 件）", "%s (%d overwritten)") % (getattr(self.main, "label", ""), self._n)

    def undo(self):
        # 先に本体を戻す（上書きした物をどける）。失敗したら退避した既存には触らない
        # （この操作は Undo の山に残り、もう一度 Ctrl+Z できる）。
        _log("replace-undo: %s" % self.label)
        self.main.undo()
        errs = []
        for b in reversed(self.backups):
            try:
                b.undo()
            except Exception as e:
                errs.append(str(e))
        if errs:
            raise UndoError("\n".join(errs))

    def redo(self):
        _log("replace-redo: %s" % self.label)
        for b in self.backups:
            b.redo()
        self.main.redo()

    def dispose(self):
        for b in self.backups:
            try:
                b.dispose()
            except Exception as _e:
                _swallow(_e, "core/undo_stack.py ReplaceOp.dispose")
        try:
            self.main.dispose()
        except Exception as _e:
            _swallow(_e, "core/undo_stack.py ReplaceOp.dispose(main)")


class ReplaceBackup:
    """«上書き» で消える既存を退避する係（r158。copy_items / move_items の replace_cb）。
    ワーカースレッドから呼ばれる（ファイル操作だけ）。

    r160（ユーザー指示 2026-12-22「ただのコピペでこのエラーが起きては駄目」）:
      1. 同じドライブの作業ごみ箱へ移す
      2. 移せなければ（使用中・権限）写しを取り、元はその場に残す
         → 呼び出し側が中身だけ上書きする
    退避先は make_stash_dir が必ずどこかに用意する。"""

    def __init__(self):
        self.ops = []          # DeleteOp（退避できた分）

    def __call__(self, path: str) -> bool:
        d = make_stash_dir(path)
        tp = os.path.join(d, os.path.basename(path.rstrip("/\\")))
        try:
            _move(path, tp, wait=1.5)
            how = "move"
        except OSError as e:
            if os.path.isdir(path) or not os.path.lexists(path):
                raise
            _log("replace-backup: 移せないので写しを取る (%s): %s" % (e, path))
            copy_file(path, tp)
            how = "copy"
        self.ops.append(DeleteOp([(path, tp)], d))
        _log("replace-backup(%s): %s -> %s" % (how, path, tp))
        return True

    def restore(self, path: str, src_intact: bool = True):
        """退避した後の書き込みが失敗・中止した時に、すぐ元の状態へ戻す（r160）。
        src_intact … 書きかけを捨ててよいか（元がまだ残っているか）。"""
        for op in reversed(self.ops):
            orig, tp = op.pairs[0]
            if orig != path or not os.path.lexists(tp):
                continue
            if os.path.lexists(path):
                if not src_intact:
                    return
                if os.path.isdir(path) and not os.path.islink(path):
                    _rmtree(path)
                else:
                    _clear_readonly(path)
                    try:
                        _retry(os.unlink, path, wait=1.5)
                    except OSError:
                        shutil.copyfile(tp, path)      # 消せない（使用中）→ 中身を書き戻す
                        self.ops.remove(op)
                        op.dispose()
                        return
            _move(tp, path)
            self.ops.remove(op)
            op.dispose()
            _log("replace-restore: %s" % path)
            return

    def wrap(self, main: _Op) -> _Op:
        """退避があれば ReplaceOp で包む（無ければ本体そのまま）。"""
        if main is None:
            return None
        return ReplaceOp(main, self.ops) if self.ops else main


# ---------------------------------------------------------------------------
# 削除の実行（作業ごみ箱へ移動）
# ---------------------------------------------------------------------------

def _same_device(a: str, b: str) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def trash_root_for(path: str) -> Optional[str]:
    """path と同じボリューム上の作業ごみ箱ルート（作成を試みる）。不可なら None。
    候補: <ボリューム>/.mfm_trash → 一時フォルダ/.mfm_trash（同一デバイスの時のみ、
    ルートが書けない環境向け）。"""
    import tempfile
    src_dir = os.path.dirname(os.path.abspath(path)) or os.path.abspath(path)
    # r160: リンク（ジャンクション）越しのパスは、表記のドライブと実体のドライブが違う
    # （C: のフォルダが D: を指す等）。表記だけで探すと同じボリュームの退避先が見つからず、
    # 上書きの取り消し・削除の取り消しができなかった。実体のドライブも候補にする。
    vols = [_volume_root(path)]
    try:
        real_vol = _volume_root(os.path.realpath(src_dir))
        if os.path.normcase(real_vol) != os.path.normcase(vols[0]):
            vols.insert(0, real_vol)
    except OSError as _e:
        _swallow(_e, "core/undo_stack.py trash_root_for(realpath)")
    cands = [os.path.join(v, TRASH_DIRNAME) for v in vols]
    cands.append(os.path.join(tempfile.gettempdir(), TRASH_DIRNAME))
    for root in cands:
        try:
            os.makedirs(root, exist_ok=True)
        except OSError:
            continue
        if not _same_device(root, src_dir):
            continue
        if os.name == "nt":
            try:
                import ctypes
                FILE_ATTRIBUTE_HIDDEN = 0x02
                ctypes.windll.kernel32.SetFileAttributesW(root, FILE_ATTRIBUTE_HIDDEN)
            except Exception as _e:
                _swallow(_e, "core/undo_stack.py:294 trash_root_for")
        return root
    return None


def make_stash_dir(path: str) -> str:
    """path を退避するための新しいフォルダ（r160）。同じボリュームの作業ごみ箱 →
    無ければ（NAS などルートに書けない場所）ユーザーフォルダ → 一時フォルダ。
    別ボリュームでも _move が写してから消すので退避できる。"""
    import tempfile
    from core.log_dir import user_log_dir

    def _roots():
        yield trash_root_for(path)
        yield os.path.join(os.path.dirname(user_log_dir()), "undo_stash")
        yield os.path.join(tempfile.gettempdir(), TRASH_DIRNAME)
    last = None
    for root in _roots():
        if not root:
            continue
        d = os.path.join(root, uuid.uuid4().hex[:12])
        try:
            os.makedirs(d)
            return d
        except OSError as e:
            last = e
    raise last or OSError("no stash dir")


def delete_to_work_trash(paths: List[str], progress_cb=None, pairs: Optional[list] = None,
                         failed_paths: Optional[list] = None):
    """削除対象を作業ごみ箱へ移動する。
    戻り値: (DeleteOp or None, 失敗リスト["path — 理由"], 直接ごみ箱送りにしたパス)
    progress_cb(i, n): 各項目後に呼ぶ（例外で中断可）。pairs を渡すと部分完了分を
    そこへ積む（キャンセル時に Undo 記録を作るため）。
    failed_paths を渡すと «失敗した生パス» をそこへ積む（r144: 呼び出し側が
    監視ハンドルを手放してから再試行できるようにするため）。"""
    paths = [p for p in paths if p and os.path.lexists(p)]
    if not paths:
        return None, [], []
    pairs = pairs if pairs is not None else []
    failed, direct = [], []
    trash_dir = None
    total = len(paths)
    if progress_cb:
        progress_cb(0, total)
    for i, p in enumerate(paths, 1):
        root = trash_root_for(p)
        moved = False
        if root:
            if trash_dir is None or not trash_dir.startswith(root):
                trash_dir = os.path.join(root, uuid.uuid4().hex[:12])
                try:
                    os.makedirs(trash_dir, exist_ok=True)
                except OSError:
                    trash_dir = None
            if trash_dir:
                dst = os.path.join(trash_dir, os.path.basename(p.rstrip("/\\")))
                n = 1
                while os.path.lexists(dst):
                    n += 1
                    dst = os.path.join(trash_dir, "%s (%d)" % (os.path.basename(p.rstrip("/\\")), n))
                try:
                    _clear_readonly(p)
                    _retry(os.rename, p, dst)  # 同一ボリューム: 高速・アトミック（使用中は待つ）
                    pairs.append((p, dst))
                    moved = True
                except OSError:
                    moved = False
        if not moved:
            # 作業ごみ箱へ移せない（別ボリューム扱い/権限/使用中）→ 直接ごみ箱へ
            bad = recycle([p])
            if bad:
                failed.append(tr("%s — 削除できません（使用中または権限なし）", "%s — cannot delete (in use or no permission)") % p)
                if failed_paths is not None:
                    failed_paths.append(p)
            else:
                direct.append(p)
        if progress_cb:
            progress_cb(i, total)
    op = DeleteOp(pairs, trash_dir) if pairs else None
    return op, failed, direct


def make_delete_op(pairs):
    """キャンセルで中断した delete_to_work_trash の部分完了分から DeleteOp を作る。"""
    if not pairs:
        return None
    return DeleteOp(list(pairs), os.path.dirname(pairs[0][1]))


# ---------------------------------------------------------------------------
# スタック
# ---------------------------------------------------------------------------

def _p4_follow(op, what):
    """Perforce に記録した操作なら、記録も戻す／やり直す（r164。別スレッド）。"""
    if getattr(op, "p4", None) is not None:
        from core.p4_record import follow
        follow(op, what)


class UndoStack:
    def __init__(self, limit: int = MAX_ENTRIES):
        self._undo: List[_Op] = []
        self._redo: List[_Op] = []
        self._limit = limit
        self._listeners = []

    def add_listener(self, fn):
        self._listeners.append(fn)

    def _notify(self):
        for fn in list(self._listeners):
            try:
                fn()
            except Exception as _e:
                _swallow(_e, "core/undo_stack.py:375 _notify")

    def push(self, op: _Op):
        if op is None:
            return
        for o in self._redo:
            o.dispose()
        self._redo.clear()
        self._undo.append(op)
        while len(self._undo) > self._limit:
            self._undo.pop(0).dispose()
        self._notify()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str:
        return self._undo[-1].label if self._undo else ""

    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""

    def undo(self) -> str:
        """1手戻す。戻り値: 操作ラベル。失敗は UndoError。"""
        if not self._undo:
            return ""
        op = self._undo[-1]
        op.undo()
        _p4_follow(op, "undo")
        self._undo.pop()
        self._redo.append(op)
        self._notify()
        return op.label

    def redo(self) -> str:
        if not self._redo:
            return ""
        op = self._redo[-1]
        op.redo()
        _p4_follow(op, "redo")
        self._redo.pop()
        self._undo.append(op)
        self._notify()
        return op.label

    def dispose_all(self):
        """アプリ終了時: 作業ごみ箱の中身を OS のごみ箱へ。"""
        for o in self._undo + self._redo:
            o.dispose()
        self._undo.clear()
        self._redo.clear()


_stack = None


def get_undo_stack() -> UndoStack:
    global _stack
    if _stack is None:
        _stack = UndoStack()
    return _stack
