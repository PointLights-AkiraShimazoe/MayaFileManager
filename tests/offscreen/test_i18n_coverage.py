# -*- coding: utf-8 -*-
"""訳を通っていない日本語が増えたら落とす（2026-12-26、全ツール共通の UI の決まり）。

tr("日本語", "English") の外にある日本語の文字列を数え、下の表の数と比べる。
落ちたら: 画面に出る文なら tr() を通す。記録（ログ）にしか出ない文、または
(日本語, English) の対で持っている文なら、理由を確かめてから表の数を直す。
"""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JA = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uff01-\uff60]")
# 記録にだけ書く関数。ここへ渡す文は数えない
LOGS = {"_mfm_log", "bridge_log", "clog", "_ilog", "_log_quiet", "_mfm_timeline", "_mfm_uilog",
        "_mfm_warn", "_compact_log", "mfm_blocking_begin", "print", "log", "_log", "launch_log",
        "_llog", "note_failure", "append", "capture_async", "set_active", "_dump", "write"}
# 記録・Maya へ送るコードの中・対で持つ表など、確かめ済みの数（増えたら落ちる）
BASE = {
    "ui/browser_area.py": 1,
    "ui/browser_context_menu_mixin.py": 1,
    "ui/main_window_dcc.py": 4,
    "ui/user_menu_tab.py": 1,
    "core/child_launch.py": 3,
    "core/dcc_log.py": 1,
    "core/log_report.py": 7,
    "core/ma_refs.py": 2,
    "core/maya_bridge.py": 1,
    "core/maya_open_guard.py": 2,
    "core/maya_save_watch.py": 6,
    "core/native_stack.py": 5,
    "core/redirection_guard.py": 5,
    "core/save_target_guard.py": 19,
    "core/scene_cleanup.py": 1,
    "core/stale_plugins.py": 2,
    "core/standby.py": 6,               # 準備の内訳（起動の記録にだけ書く）
    "core/theme_engine.py": 1,
    "core/integrations/base.py": 1,
    "core/integrations/cloud_provider.py": 7,
    "main.py": 10,
}


def _name(f):
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _is_pair(n):
    """(日本語, English) の対を含むタプル・リスト。"""
    s = [e.value for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return any(JA.search(x) for x in s) and any(x and not JA.search(x) for x in s)


def scan(path):
    tree = ast.parse(open(path, encoding="utf-8-sig").read())
    out = []

    def walk(n):
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
            return                                    # 説明文（docstring）
        if isinstance(n, ast.Call) and _name(n.func) in LOGS | {"tr", "_tr", "_swallow", "swallow"}:
            return
        if isinstance(n, (ast.Tuple, ast.List)) and _is_pair(n):
            return
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and JA.search(n.value):
            out.append((n.lineno, n.value.replace("\n", "\\n")[:60]))
        for c in ast.iter_child_nodes(n):
            walk(c)
    walk(tree)
    return out


def files():
    for d in ("ui", "core"):
        for cur, _s, names in os.walk(os.path.join(ROOT, d)):
            for n in sorted(names):
                if n.endswith(".py"):
                    yield os.path.join(cur, n)
    yield os.path.join(ROOT, "main.py")


def static_tr(path):
    """読み込み時に 1 度だけ評価される tr()（言語を切り替えても変わらない）。"""
    bad = []

    def walk(n, inside):
        for c in ast.iter_child_nodes(n):
            f = inside or isinstance(n, (ast.FunctionDef, ast.Lambda))
            if isinstance(c, ast.Call) and _name(c.func) in ("tr", "_tr") and not f:
                bad.append(c.lineno)
            walk(c, f)
    walk(ast.parse(open(path, encoding="utf-8-sig").read()), False)
    return bad


def main():
    fails = []
    for p in files():
        rel = os.path.relpath(p, ROOT).replace("\\", "/")
        hits = scan(p)
        if "--print" in sys.argv:
            if hits:
                print('    "%s": %d,' % (rel, len(hits)))
                if "-v" in sys.argv:
                    for h in hits:
                        print("        # %d %s" % h)
            continue
        if len(hits) > BASE.get(rel, 0):
            fails.append(rel)
            print("FAIL %s: 訳を通っていない日本語 %d 件（許容 %d）" % (rel, len(hits), BASE.get(rel, 0)))
            for h in hits:
                print("      %d: %s" % h)
        for ln in static_tr(p):
            fails.append(rel)
            print("FAIL %s:%d tr() が読み込み時に固まる（関数の中で呼ぶ）" % (rel, ln))
    print("FAILED" if fails else "ALL OK")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
