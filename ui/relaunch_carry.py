# -*- coding: utf-8 -*-
"""窓の作り直し（言語・大きさ・テーマの «今すぐ反映»）で引き継ぐもの（2026-12-26）。

MainWindow._relaunch_ui は窓を丸ごと作り直す。設定に残らないもの
（選択・フィルタ・戻る/進む・開いている道具窓と書きかけの入力）は、
何もしないとここで消える。古い窓から取り出し、新しい窓へ渡す。

道具窓は carry_state() / apply_carry(state) を持っていれば、書きかけの
入力ごと開き直す。持っていない窓は «開き直すだけ»。
"""
from core.compat import QTimer
from core.diag import swallow as _swallow

_PROXY_KEYS = ("_col_filters", "_col_excludes", "_col_sorts", "_filter")

# 道具窓: 属性名 → 新しい窓での開き方（new, 引き継ぐ値）
_OPENERS = {
    "_settings_dlg": lambda w, st: w._open_settings(),
    "_preset_editor_dlg": lambda w, st: w._open_preset_editor(),
    "_batch_rename_dlg": lambda w, st: w._open_batch_rename(list(st["paths"])),
    "_reference_editor_dlg": lambda w, st: (
        w._open_reference_editor_for(st["path"]) if st.get("path")
        else w._open_reference_editor()),
    "_maya_launch_dlg": lambda w, st: w._open_maya_launch_setup(),
    "_about_dlg": lambda w, st: w._about(),
}


def _area_state(a):
    b = a.browser
    st = {"proxy": {}, "selection": [], "history": None, "bm_filter": "", "qn": None}
    try:
        st["proxy"] = {k: (dict(v) if isinstance(v, dict) else v)
                       for k, v in ((k, getattr(b._proxy, k)) for k in _PROXY_KEYS)}
        st["selection"] = list(b._column_view._drop_ancestor_dirs(b._get_selected_paths()))
        st["history"] = (list(b._history), b._history_index)
        st["bm_filter"] = a.bookmark_panel._filter_edit.text()
        dlg = getattr(a.quick_nav, "_mfm_qn_editor", None)
        if dlg is not None:
            st["qn"] = _dialog_state(dlg)
    except Exception as _e:
        _swallow(_e, "ui/relaunch_carry.py _area_state")
    return st


def _dialog_state(d):
    st = d.carry_state() if hasattr(d, "carry_state") else {}
    g = d.geometry()
    st["_pos"] = (g.x(), g.y())
    return st


def busy_dialog(win):
    """今閉じると困る道具窓（保存の途中など）があれば True。"""
    for attr in _OPENERS:
        d = getattr(win, attr, None)
        try:
            if d is not None and getattr(d, "_busy", None) is not None:
                return True
        except RuntimeError:
            continue
    return False


def capture(win):
    """古い窓から引き継ぐものを取り出す。道具窓を閉じる前に呼ぶ。"""
    out = {"areas": [_area_state(a) for a in getattr(win, "_areas", [])], "dialogs": {}}
    for attr in _OPENERS:
        d = getattr(win, attr, None)
        if d is None:
            continue
        try:
            if d.isVisible():
                out["dialogs"][attr] = _dialog_state(d)
        except Exception as _e:
            _swallow(_e, "ui/relaunch_carry.py capture(%s)" % attr)
    return out


def seed_area(area, st):
    """カラムが作られる前に、フィルタと並び順を入れておく。"""
    try:
        for k, v in (st.get("proxy") or {}).items():
            setattr(area.browser._proxy, k, dict(v) if isinstance(v, dict) else v)
    except Exception as _e:
        _swallow(_e, "ui/relaunch_carry.py seed_area")


def _reopen(d, st):
    if d is None:
        return
    if hasattr(d, "apply_carry"):
        d.apply_carry(st)
    if st.get("_pos"):
        d.move(*st["_pos"])


def restore(win, carry):
    """新しい窓へ渡す（窓を出した後に呼ぶ）。"""
    for a, st in zip(getattr(win, "_areas", []), carry.get("areas") or []):
        try:
            if st["history"] and st["history"][0]:
                a.browser._history, a.browser._history_index = st["history"]
            if st["bm_filter"]:
                a.bookmark_panel._filter_edit.setText(st["bm_filter"])
            if st["selection"]:
                a.browser.select_paths_when_visible(st["selection"])
            if st["qn"] is not None:
                a.quick_nav._edit_presets()
                _reopen(a.quick_nav._mfm_qn_editor, st["qn"])
        except Exception as _e:
            _swallow(_e, "ui/relaunch_carry.py restore(area)")
    for attr, st in (carry.get("dialogs") or {}).items():
        try:
            _OPENERS[attr](win, st)
            _reopen(getattr(win, attr, None), st)
        except Exception as _e:
            _swallow(_e, "ui/relaunch_carry.py restore(%s)" % attr)


def restore_later(win, carry):
    QTimer.singleShot(0, lambda: restore(win, carry))
