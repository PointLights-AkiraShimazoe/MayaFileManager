# -*- coding: utf-8 -*-
"""自分の版の配色（2026-12-26）。UI のモジュールは先頭でここから import する。

関数の中で `from core.theme_engine import qss_vars` と書くと、呼ぶたびに sys.modules を見る。
Maya の中で別の版の MFM を開くと sys.modules がその版の物に替わるので、まだ残っている窓が
別の版の配色を読み、色の名前が無くて列を作れず、Maya ごと落ちた。ここは読み込んだ時の
theme_engine を «モジュールのまま» 覚えておく。名前は呼ぶ時に引くので、読み込みの途中でも
ImportError にならない（r82）。"""
from core import theme_engine as _te


def qss_vars(*a, **k):
    return _te.qss_vars(*a, **k)


def current_mode():
    return _te.current_mode()


def set_mode(mode):
    return _te.set_mode(mode)


def get_colors(*a):
    return _te.get_colors(*a)


def area_accents(*a):
    return _te.area_accents(*a)


def switch_colors(*a):
    return _te.switch_colors(*a)


def apply_theme(*a, **k):
    return _te.apply_theme(*a, **k)


def apply_to_window(*a, **k):
    return _te.apply_to_window(*a, **k)
