# -*- coding: utf-8 -*-
"""Maya の中で別の版に入れ替わっても、残っている窓が落ちない（2026-12-26、Maya 2024 で確認）。

新しい版を開いた直後に前の版を開くと、sys.modules が前の版の物に替わる。残っている窓が
前の版の配色を読むと、色の名前が無くて列を作れず、Qt に None が返って Maya ごと落ちた。"""
import os
import shutil
import sys
from _common import QTest, columns, finish, make_panel, run, tmpdir

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def swap():
    """«色の少ない前の版» を作り、sys.modules をそれに入れ替える。"""
    old = os.path.join(tmpdir(), "old")
    for d in ("core", "ui", "config"):
        shutil.copytree(os.path.join(ROOT, d), os.path.join(old, d),
                        ignore=shutil.ignore_patterns("__pycache__"))
    with open(os.path.join(old, "core", "theme_engine.py"), "a", encoding="utf-8") as f:
        f.write("\n\n_all = qss_vars\ndef qss_vars(*a):\n    v = dict(_all(*a))\n"
                "    for k in ('primary_edge', 'field_edge_hover', 'fill_subtle_hover'):\n"
                "        v.pop(k, None)\n    return v\n")
    for n in list(sys.modules):
        if n.split(".")[0] in ("core", "ui"):
            del sys.modules[n]
    sys.path.insert(0, old)
    from core import theme_engine
    assert theme_engine.__file__.startswith(old) and "primary_edge" not in theme_engine.qss_vars()


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    base = tmpdir()
    for p in ("a/b/c", "x/y/z"):
        os.makedirs(os.path.join(base, p))
    b = make_panel()
    b.navigate_to(os.path.join(base, "a"))
    QTest.qWait(1500)
    view = b._column_view
    errors = []
    hook = sys.excepthook
    sys.excepthook = lambda *e: errors.append(repr(e[1]))
    err = sys.stderr

    class Tee:
        def write(self, s):
            errors.append(s) if "Error" in s else None
            return err.write(s)

        def flush(self):
            err.flush()
    sys.stderr = Tee()
    try:
        # 列の見出しを作れなくても、列は返す（None を返すと Qt の中で落ちる）
        cls = type(view)
        real = cls._build_column_header
        def broken(*_a):
            raise KeyError("primary_edge")
        cls._build_column_header = broken
        try:
            col = cls.createColumn(view, view.rootIndex())
        except KeyError:
            col = None
        cls._build_column_header = real
        check(col is not None, "見出しを作れない時も、列は返す")
        if col is not None:
            col.hide()

        swap()
        b.navigate_to(os.path.join(base, "x", "y"))
        QTest.qWait(1500)
        cs = columns(b)
        check(cs and all(getattr(c, "_mfm_header", None) is not None for c in cs if c.isVisible()
                         and getattr(c, "_mfm_folder_path", "")),
              "入れ替わった後も、列に見出しが付く（%d 列）" % len(cs))
        b.grab()
        for h in [c._mfm_resize_handle for c in cs if getattr(c, "_mfm_resize_handle", None)]:
            h.grab()
        QTest.qWait(200)
    finally:
        sys.stderr = err
        sys.excepthook = hook
    keys = [e.strip()[:120] for e in errors if "KeyError" in e]
    check(not keys, "配色は自分の版の物を読む %r" % keys[:3])


run(step)
