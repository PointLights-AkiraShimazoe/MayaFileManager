# -*- coding: utf-8 -*-
"""r165: 大きいファイルのコピー中は «何 MB / 何 MB» を出し、途中でもキャンセルできる。"""
import errno, os, shutil, stat, time
from _common import *  # noqa: F401,F403
from _common import app, make_panel, tmpdir, finish, run
from core.compat import QProgressDialog
import core.copy_progress as cp
import core.file_operations as fo
import ui.browser_fileops_mixin as fm
from core.undo_stack import ReplaceBackup

FAILS, MSGS = [], []
root = tmpdir()
b = make_panel()
MB = 1024 * 1024


def check(c, m):
    print(("OK   " if c else "FAIL ") + m)
    if not c:
        FAILS.append(m)


def big(p, mb=24, seed=b"a", ro=False):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        for i in range(mb):
            f.write((seed + b"%07d" % i) * (MB // 8))
    os.utime(p, (1700000000, 1700000000))
    if ro:
        os.chmod(p, stat.S_IREAD)
    return p


def same(a, c):
    with open(a, "rb") as x, open(c, "rb") as y:
        return x.read() == y.read()


def wait(fn, t=20.0):
    t0 = time.time()
    while time.time() - t0 < t:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.005)
    return False


class Stop(fo.OperationCancelled):
    pass


def stopper(after):
    n = [0]

    def cb(name, done, total):
        n[0] += 1
        if done >= after:
            raise Stop()
    return cb


def main():
    cp.INTERVAL = 0.0
    A, B = os.path.join(root, "A"), os.path.join(root, "B")
    os.makedirs(B)
    src = big(os.path.join(A, "big.ma"), ro=True)
    # 1) 途中の量が届き、中身・日時・属性は copy2 と同じ
    seen = []
    with cp.watch(lambda *a: seen.append(a)):
        fo.copy_items([src], B)
    out = os.path.join(B, "big.ma")
    ref = os.path.join(root, "ref.ma"); shutil.copy2(src, ref)
    sa, sb = os.stat(out), os.stat(ref)
    check(same(src, out) and (sa.st_mtime, sa.st_mode) == (sb.st_mtime, sb.st_mode), "中身・日時・属性が copy2 と同じ")
    mids = [d for _n, d, t in seen if 0 < d < t]
    check(len(mids) >= 3 and mids == sorted(mids) and seen[-1][1] == seen[-1][2] == 24 * MB and seen[0][0] == "big.ma",
          "途中の量が届く（%d 回）" % len(seen))
    # 2) 小さいファイル・watch の外では何も呼ばない
    seen.clear(); small = big(os.path.join(A, "s.ma"), 1)
    with cp.watch(lambda *a: seen.append(a)):
        fo.copy_items([small], B)
    fo.duplicate_items([(src, os.path.join(A, "dup.ma"))])
    check(not seen and same(src, os.path.join(A, "dup.ma")), "小さいファイルと watch の外は今までどおり")
    # 3) 途中でキャンセル → 書きかけは残らない
    C = os.path.join(root, "C"); os.makedirs(C)
    try:
        with cp.watch(stopper(6 * MB)):
            fo.copy_items([src], C)
        check(False, "キャンセルが伝わる")
    except Stop:
        check(os.listdir(C) == [], "キャンセルで書きかけが残らない %r" % os.listdir(C))
    # 4) 上書きの途中でキャンセル → 元のファイルに戻る（止める合図が出続けても）
    old = big(os.path.join(C, "big.ma"), 10, b"o"); keep = open(old, "rb").read()
    try:
        with cp.watch(stopper(6 * MB)):
            fo.copy_items([src], C, conflict_cb=lambda *_a: fo.CONFLICT_OVERWRITE, replace_cb=ReplaceBackup())
        check(False, "上書きのキャンセルが伝わる")
    except Stop:
        check(open(old, "rb").read() == keep, "上書きを途中で止めると元のファイルに戻る")
    # 5) 別ドライブへの移動（os.rename が «別ドライブ» を返す状況）
    real = os.rename

    def cross(a, c, *k, **kw):
        if os.path.basename(os.path.dirname(c)) == "X" or os.path.basename(c) == "tree":
            raise OSError(errno.EXDEV, "cross-device")
        return real(a, c, *k, **kw)
    X = os.path.join(root, "X"); os.makedirs(X)
    big(os.path.join(root, "M", "tree", "1.ma"), 12); big(os.path.join(root, "M", "tree", "2.ma"), 12)
    tree = os.path.join(root, "M", "tree")
    os.rename = cross
    try:
        n = [0]

        def second(name, done, total):
            if name == "2.ma" and done >= 4 * MB:
                raise Stop()
        try:
            with cp.watch(second):
                fo.move_items([tree], X)
            check(False, "移動のキャンセルが伝わる")
        except Stop:
            check(sorted(os.listdir(tree)) == ["1.ma", "2.ma"] and os.listdir(X) == [],
                  "別ドライブへの移動を止めると、元は全部残り写し先は空 %r" % os.listdir(X))
        seen.clear()
        with cp.watch(lambda *a: seen.append(a)):
            fo.move_items([tree], X)
        check(not os.path.exists(tree) and sorted(os.listdir(os.path.join(X, "tree"))) == ["1.ma", "2.ma"] and len(seen) > 4,
              "別ドライブへの移動でも量が届く")
    finally:
        os.rename = real
    # 6) 画面: 量とバー、キャンセル、Ctrl+Z / Y
    fm.QMessageBox.critical = staticmethod(lambda *a, **k: MSGS.append(a[2]))
    fm.QMessageBox.warning = staticmethod(lambda *a, **k: MSGS.append(a[2]))
    hold = [True]
    orig = cp.size_text
    real_cf = cp.copy_file

    def slow(name_cb):
        def cb(name, done, total):
            name_cb(name, done, total)
            time.sleep(0.05)
        return cb
    rw = cp.watch
    cp.watch = lambda cb: rw(slow(cb) if cb else None)
    D = os.path.join(root, "D"); os.makedirs(D)

    def dlg():
        return next((x for x in b.findChildren(QProgressDialog) if x.isVisible()), None)
    b._transfer_with_progress([src], D, False, "貼り付け")
    check(wait(lambda: dlg() is not None and " MB / 24 MB" in dlg().labelText() and 0 < dlg().value() < dlg().maximum(), 8),
          "画面に «… MB / 24 MB» と途中のバーが出る")
    if dlg():
        t = dlg().labelText(); print("      " + repr(t))
        check("big.ma" in t and "(0 / 1)" in t, "名前と件数も出る")
    check(wait(lambda: os.path.exists(os.path.join(D, "big.ma")) and dlg() is None) and same(src, os.path.join(D, "big.ma")), "最後まで写る")
    b._undo_op(); check(wait(lambda: not os.listdir(D)), "Ctrl+Z")
    b._redo_op(); check(wait(lambda: os.listdir(D) == ["big.ma"]), "Ctrl+Y")
    wait(lambda: False, 0.4)
    E = os.path.join(root, "E"); os.makedirs(E)
    b._transfer_with_progress([src], E, False, "貼り付け")
    wait(lambda: dlg() is not None and dlg().value() > 0, 8)
    d = dlg()
    t0 = time.time()
    if d:
        d.canceled.emit(); d.cancel()
    from core import file_locks
    check(wait(lambda: not file_locks.busy_paths(), 5) and os.listdir(E) == [], "画面のキャンセルで途中でも止まり、書きかけなし（%.1f 秒）" % (time.time() - t0))
    check(cp.size_text(412 * MB, 992 * MB) == "412 MB / 992 MB" and cp.size_text(1536 * MB, 3072 * MB) == "1.50 GB / 3.00 GB", "単位")
    check(not MSGS, "エラーの窓が出ていない %r" % MSGS)
    finish(not FAILS)


run(main, delay=300, timeout=90000)
