# -*- coding: utf-8 -*-
"""r160: 別ドライブを指すリンク（ジャンクション）の中でも、上書きコピペ・Undo・削除が
必ず通る（ユーザー報告 2026-12-22「ただのコピペでこのエラーが起きては駄目」）。"""
import os, shutil, uuid
from _common import *  # noqa: F401,F403
from _common import tmpdir, finish, run
import core.undo_stack as us
import core.file_operations as fo

FAILS = []
HERE = os.path.dirname(os.path.abspath(__file__))


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def w(p, t):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)


def r(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


OVER = lambda s, d: fo.CONFLICT_OVERWRITE  # noqa: E731


def roundtrip(tag, src, dst_dir, move):
    t = os.path.join(dst_dir, os.path.basename(src))
    w(src, "NEW"); w(t, "OLD")
    bk, pairs = us.ReplaceBackup(), []
    try:
        (fo.move_items if move else fo.copy_items)([src], dst_dir, conflict_cb=OVER,
                                                   pairs=pairs, replace_cb=bk)
    except Exception as e:
        check(False, "%s: 上書きが通る %r" % (tag, e))
        return
    check(r(t) == "NEW", "%s: 上書きが通る" % tag)
    op = bk.wrap((us.MoveOp if move else us.CopyOp)(pairs))
    op.undo(); check(r(t) == "OLD" and r(src) == "NEW", "%s: Ctrl+Z で元の中身" % tag)
    op.redo(); check(r(t) == "NEW", "%s: Ctrl+Y で上書き後" % tag)
    op.undo(); check(r(t) == "OLD" and r(src) == "NEW", "%s: もう一度 Ctrl+Z" % tag)
    op.dispose()


def main():
    tmp = tmpdir()
    other = os.path.join(HERE, "..", "..", "_linktest_" + uuid.uuid4().hex[:8])
    other = os.path.normpath(other)
    os.makedirs(other)
    link = os.path.join(tmp, "proj")
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(other, link)
        else:
            os.symlink(other, link, target_is_directory=True)
        cross = os.stat(link).st_dev != os.stat(tmp).st_dev
        print("別ドライブのリンク:", cross, other)
        d = os.path.join(link, "post"); os.makedirs(d)
        for mv in (False, True):
            k = "移動" if mv else "コピー"
            roundtrip("リンク内 " + k, os.path.join(link, "src", "a.py"), d, mv)
            roundtrip("ドライブ越し " + k, os.path.join(tmp, "src", "b.py"), d, mv)
        # 削除も取り消せる（ごみ箱へ直接送らない）
        p = os.path.join(d, "del.py"); w(p, "D")
        has_trash = us.trash_root_for(p) is not None    # Linux の検証環境では作れない
        check(has_trash or os.name != "nt", "リンク先のドライブに退避先を用意できる")
        op, failed, direct = us.delete_to_work_trash([p]) if has_trash else (None, [], [])
        check(not has_trash or op is not None and not failed and not direct, "リンク内の削除は取り消せる形で行う")
        if op:
            op.undo(); check(r(p) == "D", "リンク内の削除を Ctrl+Z")
            op.dispose()
        # 同じドライブに退避先が作れない場所（NAS 等）
        keep = us.trash_root_for
        us.trash_root_for = lambda _p: None
        try:
            for mv in (False, True):
                roundtrip("退避先なし " + ("移動" if mv else "コピー"),
                          os.path.join(link, "src", "c.py"), d, mv)
        finally:
            us.trash_root_for = keep
        # 他のアプリが開いている（移せない）→ 中身だけ上書き
        s, t = os.path.join(link, "src", "e.py"), os.path.join(d, "e.py")
        w(s, "NEW"); w(t, "OLD")
        bk, pairs = us.ReplaceBackup(), []
        keep_mv = us._move
        if os.name != "nt":
            us._move = lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "busy"))
        f = open(t, encoding="utf-8")
        try:
            fo.copy_items([s], d, conflict_cb=OVER, pairs=pairs, replace_cb=bk)
            check(r(t) == "NEW", "使用中でも上書きが通る")
        except Exception as e:
            check(False, "使用中でも上書きが通る %r" % e)
        finally:
            f.close(); us._move = keep_mv
        op = bk.wrap(us.CopyOp(pairs)); op.undo()
        check(r(t) == "OLD", "使用中だった物も Ctrl+Z で戻る"); op.dispose()
        # 書き込みの途中で失敗 → 既存がその場で戻る
        real = shutil.copy2

        def bad(a, b, **k):
            if os.path.normcase(str(a)) == os.path.normcase(s):
                with open(b, "w") as g:
                    g.write("HALF")
                raise OSError(28, "No space left")
            return real(a, b, **k)
        bk, msg = us.ReplaceBackup(), ""
        fo.shutil.copy2 = bad
        try:
            fo.copy_items([s], d, conflict_cb=OVER, replace_cb=bk)
        except fo.FileOperationError as e:
            msg = str(e)
        finally:
            fo.shutil.copy2 = real
        check(r(t) == "OLD" and not bk.ops, "失敗したら既存がその場で戻る %r" % r(t))
        check(msg and len(msg) < 60 and len(msg.splitlines()) == 2, "文面は短い %r" % msg)
        # 写し終えた直後のキャンセル → 取り消せる
        bk, pairs = us.ReplaceBackup(), []

        def cb(i, n):
            if n and i >= n:
                raise fo.OperationCancelled()
        try:
            fo.copy_items([s], d, progress_cb=cb, conflict_cb=OVER, pairs=pairs, replace_cb=bk)
        except fo.OperationCancelled:
            pass
        op = bk.wrap(us.CopyOp(pairs)); op.undo()
        check(r(t) == "OLD", "キャンセル直後でも Ctrl+Z で戻る"); op.dispose()
    except Exception as e:
        import traceback
        traceback.print_exc()
        check(False, "例外 %r" % e)
    finally:
        # リンクを先に外す（中身を消さないため）
        try:
            os.rmdir(link) if os.name == "nt" else os.unlink(link)
        except OSError as e:
            print("link:", e)
        shutil.rmtree(other, ignore_errors=True)
    with open(os.path.join(HERE, "..", "..", "mfm_link_test.log"), "w", encoding="utf-8") as g:
        g.write("\n".join(FAILS) or "ALL OK cross=%s" % cross)
    finish(not FAILS)


run(main, delay=200)
