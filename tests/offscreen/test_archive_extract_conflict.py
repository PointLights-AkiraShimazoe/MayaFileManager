# -*- coding: utf-8 -*-
"""r159: 書庫の解凍で同じ名前があったら聞く（ユーザー指示 2026-12-22）。
選んだとおり（上書き／名前を変えて／スキップ／中止）になり、Ctrl+Z で解凍前に戻る。"""
import os, zipfile
from _common import *  # noqa: F401,F403
from _common import app, tmpdir, finish, run
from core.file_operations import CONFLICT_OVERWRITE, CONFLICT_RENAME, CONFLICT_SKIP
from core.undo_stack import get_undo_stack
import ui.conflict_dialog as cd
from ui.archive_column import extract_with_conflicts

root = tmpdir()
FAILS = []
ASKED = []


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


class Dlg:
    choice_value = CONFLICT_OVERWRITE
    ok = True

    def __init__(self, src, dst, remaining=0, parent=None, copy=False, verb=None):
        ASKED.append((os.path.basename(dst), verb))

    def exec_(self):
        return 1 if Dlg.ok else 0
    exec = exec_

    def choice(self):
        return Dlg.choice_value if Dlg.ok else None

    def apply_to_all(self):
        return False


cd.ConflictDialog = Dlg
arc = os.path.join(root, "pack.zip")
with zipfile.ZipFile(arc, "w") as z:
    z.writestr("a.txt", "NEW")
    z.writestr("sub/b.txt", "B")
    z.writestr("sub/x.txt", "NEWX")


def fresh(name):
    d = os.path.join(root, name)
    w(os.path.join(d, "a.txt"), "OLD")
    w(os.path.join(d, "sub", "x.txt"), "OLDX")
    w(os.path.join(d, "sub", "keep.txt"), "K")
    return d


def main():
    st = get_undo_stack()
    # 上書き
    d = fresh("ow"); ASKED.clear(); Dlg.ok = True; Dlg.choice_value = CONFLICT_OVERWRITE
    made = extract_with_conflicts(None, arc, None, d)
    check(sorted(n for n, _v in ASKED) == ["a.txt", "x.txt"] and all(v == "extract" for _n, v in ASKED),
          "同じ名前のファイルだけ聞く（解凍の文言） %r" % ASKED)
    check(r(os.path.join(d, "a.txt")) == "NEW" and r(os.path.join(d, "sub", "x.txt")) == "NEWX",
          "上書き: 新しい中身")
    check(r(os.path.join(d, "sub", "b.txt")) == "B" and r(os.path.join(d, "sub", "keep.txt")) == "K",
          "上書き: 新しいファイルは増え、既存だけのファイルは残る")
    check(sorted(os.listdir(d)) == ["a.txt", "sub"], "一時フォルダが残らない／連番ができない %r" % os.listdir(d))
    check(not any(n.startswith(".mfm_extract_") for n in os.listdir(root)), "一時フォルダが残らない（親）")
    st.undo()
    check(r(os.path.join(d, "a.txt")) == "OLD" and r(os.path.join(d, "sub", "x.txt")) == "OLDX",
          "Ctrl+Z: 上書きした既存が戻る")
    check(not os.path.exists(os.path.join(d, "sub", "b.txt")) and r(os.path.join(d, "sub", "keep.txt")) == "K",
          "Ctrl+Z: 解凍で増えた物だけ消え、既存は残る")
    st.redo()
    check(r(os.path.join(d, "a.txt")) == "NEW" and r(os.path.join(d, "sub", "b.txt")) == "B",
          "Ctrl+Y: 解凍後に戻る")
    st.undo()
    check(r(os.path.join(d, "a.txt")) == "OLD", "2 回目の Ctrl+Z でも元どおり")
    # スキップ
    d = fresh("sk"); Dlg.choice_value = CONFLICT_SKIP
    extract_with_conflicts(None, arc, None, d)
    check(r(os.path.join(d, "a.txt")) == "OLD" and r(os.path.join(d, "sub", "b.txt")) == "B",
          "スキップ: 既存はそのまま、無い物だけ解凍")
    # 名前を変えて
    d = fresh("rn"); Dlg.choice_value = CONFLICT_RENAME
    extract_with_conflicts(None, arc, None, d)
    names = sorted(os.listdir(d))
    check(r(os.path.join(d, "a.txt")) == "OLD" and len([n for n in names if n.startswith("a")]) == 2,
          "名前を変えて: 両方残る %r" % names)
    # 中止
    d = fresh("cx"); Dlg.ok = False
    n0 = len(st._undo)
    res = extract_with_conflicts(None, arc, None, d)
    check(res is None and r(os.path.join(d, "a.txt")) == "OLD"
          and not os.path.exists(os.path.join(d, "sub", "b.txt")) and len(st._undo) == n0,
          "中止: 何も変わらない")
    check(not any(n.startswith(".mfm_extract_") for n in os.listdir(root)), "中止でも一時フォルダが残らない")
    # 新しいフォルダへ
    Dlg.ok = True; ASKED.clear()
    nd = os.path.join(root, "newdest")
    extract_with_conflicts(None, arc, None, nd)
    check(not ASKED and r(os.path.join(nd, "sub", "b.txt")) == "B", "新しいフォルダへは聞かずに解凍")
    st.undo()
    check(not os.path.exists(nd), "Ctrl+Z で作ったフォルダごと消える")
    try:
        st.redo()
    except Exception as e:
        print("redo error:", e)
    check(r(os.path.join(nd, "a.txt")) == "NEW", "Ctrl+Y で戻る %r %r" % (os.listdir(nd) if os.path.isdir(nd) else None, r(os.path.join(nd, "a.txt"))))
    finish(not FAILS)


run(main, delay=300)
