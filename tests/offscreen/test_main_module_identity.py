# -*- coding: utf-8 -*-
"""起動したスクリプトと «import main» が同じ物であること（2026-12-26）。

別物だと、言語や大きさを変えて窓を作り直した後、二重起動で前に出す窓が古いままになる。"""
import os
import runpy
import sys
from _common import finish, run

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def step():
    argv, saved = sys.argv, {k: sys.modules.pop(k, None) for k in ("main",)}
    real = sys.modules["__main__"]
    got = {}
    from core import redirection_guard as rg
    keep = rg.relaunch_via_explorer_if_needed

    def stop(log=None):              # 画面を出す直前まで本物の入口を通す
        import main
        main.register_main_window("新しい窓")
        got["same"] = main is sys.modules["__main__"]
        got["win"] = sys.modules["__main__"].active_main_window()
        return True
    rg.relaunch_via_explorer_if_needed = stop
    sys.argv = ["main.py"]
    try:
        runpy.run_path(os.path.join(ROOT, "main.py"), run_name="__main__")
    except SystemExit:
        pass
    finally:
        rg.relaunch_via_explorer_if_needed = keep
        sys.argv = argv
        sys.modules["__main__"] = real
        if saved["main"] is not None:
            sys.modules["main"] = saved["main"]
        else:
            sys.modules.pop("main", None)
    print(got)
    finish(got == {"same": True, "win": "新しい窓"})


run(step, delay=200)
