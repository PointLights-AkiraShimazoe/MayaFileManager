# -*- coding: utf-8 -*-
"""MFM 自身の窓とブラウザだけを数える（2026-12-26）。

Maya の中で QApplication.topLevelWidgets() / allWidgets() を呼ぶと、Maya やほかのツールの
部品まで Python に包む。消えかけの部品に触れて Maya が落ちたり、ほかのツールの部品が後で
«already deleted» になったりするので使わない。本体の窓の下と、自分で登録した物だけを見る。"""
import weakref

from core.compat import QWidget, is_alive

_panels = weakref.WeakSet()


def add_panel(panel):
    _panels.add(panel)


def panels() -> list:
    """生きている BrowserPanel。"""
    return [p for p in list(_panels) if is_alive(p)]


def child_windows(win) -> list:
    """win から開いた、今見えている窓（ダイアログ・メニュー・道具窓。win 自身は含まない）。"""
    if not is_alive(win):
        return []
    out = []
    for w in win.findChildren(QWidget):
        try:
            if w.isWindow() and w.isVisible():
                out.append(w)
        except RuntimeError:
            continue                 # たどる間に消えた
    return out
