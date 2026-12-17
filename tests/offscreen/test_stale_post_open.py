# -*- coding: utf-8 -*-
"""2026-12-17（ユーザー報告: クリーンアップを実行しても消えないまま開く／点検の窓が出たまま）。

* 開いた後に Maya の中で、選んだプラグインの要求と、そのプラグインの不明なノードを外す
  （ファイルの記述だけ消しても、不明なノードが残ると Maya は要求を戻す）
* その時に Maya 側の進み具合の窓も必ず閉じる"""
import os
import sys
import types
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from core import scene_cleanup as sc

log = []


class _Cmds:
    def progressWindow(self, **k):
        log.append(("progress", k))

    def ls(self, type=None):
        return ["oldNode1", "keepNode", "oldNode2"]

    def unknownNode(self, n, q=True, plugin=True):
        return {"oldNode1": "oldRender2011.mll", "oldNode2": "oldRender2011", "keepNode": "mtoa"}[n]

    def objExists(self, n):
        return True

    def lockNode(self, n, lock=False):
        pass

    def delete(self, n):
        log.append(("delete", n))

    def unknownPlugin(self, *a, **k):
        if k.get("q"):
            return ["oldRender2011", "mtoa"]
        log.append(("unplug", a[0]))


maya = types.ModuleType("maya")
cm = _Cmds()
sys.modules["maya"] = maya
sys.modules["maya.cmds"] = cm
maya.cmds = cm
code = sc.post_open_code(["oldRender2011"])
assert "\n" not in code
r = eval(code, {})
assert r == "post:1:2", r
assert ("delete", "oldNode1") in log and ("delete", "oldNode2") in log and ("delete", "keepNode") not in log, log
assert ("unplug", "oldRender2011") in log and ("unplug", "mtoa") not in log, log
assert log[0] == ("progress", {"endProgress": True}), log[0]
print("post-open cleanup: OK")
print("ALL OK")
