# -*- coding: utf-8 -*-
"""2026-12-18（ユーザー指示）: 何も問題が無い時はクリーンアップの窓を出さずに Maya で開く。

«残す» と登録したプラグイン・«残す／何もしない» と登録した項目・フレームレートの違い（情報だけ）
しか無ければ窓は出さない。未判別や «削除» と登録したものがあれば出す。"""
from _common import *  # noqa: F401,F403
from _common import finish, run
from core import scene_cleanup as sc


def step():
    keep = {"mtoa": {"name": "mtoa", "remove": False}, "oldplug": {"name": "oldPlug", "remove": True}}
    base = {"path": "x.ma", "top": [], "refs": {}, "extras": {}}
    assert not sc.needs_dialog(None, keep)
    assert not sc.needs_dialog(dict(base, top=["mtoa"]), keep), "«残す» と登録したものだけなら出さない"
    assert not sc.needs_dialog(dict(base, refs={"mtoa": ["r.mb"]}), keep), "参照先も同じ"
    assert sc.needs_dialog(dict(base, top=["oldPlug"]), keep), "«削除» と登録したものは出す"
    assert sc.needs_dialog(dict(base, refs={"newPlug": ["r.mb"]}), keep), "未判別は出す"
    fps_only = dict(base, extras={"r.ma": {"usd": False, "techenum": 0, "locknode": 0, "fps_diff": True}})
    assert not sc.needs_dialog(fps_only, keep), "フレームレートの違いだけなら出さない"
    tech = dict(base, extras={"x.ma": {"usd": False, "techenum": 3, "locknode": 0}})
    assert sc.needs_dialog(tech, keep), "未判別の項目は出す"
    kept = dict(keep, __cleanup__={"techenum": "keep"})
    assert not sc.needs_dialog(tech, kept), "«残す» と登録した項目だけなら出さない"
    assert sc.needs_dialog(tech, dict(keep, __cleanup__={"techenum": "remove"})), "«消す» と登録した項目は出す"
    print("needs_dialog: OK")
    finish(True)


run(step, delay=100)
