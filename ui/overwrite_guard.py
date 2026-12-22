# -*- coding: utf-8 -*-
"""D&D・貼り付け・解凍の «上書き» でも、保存と同じチェックアウトの確認をする（r162）。

ユーザー指示（2026-12-22）「保存という機能として他すべてが統一仕様である必要があります」。
上書きされるファイルが読み取り専用（Perforce で未チェックアウト等）なら、始める前に
まとめて 1 回だけ聞く:
    チェックアウトして上書き ／ 書き込み可能にして上書き ／ 中止
状態の判定・選択肢・文言は «シーンを保存» と同じ core/save_target_guard.py を使う。
調べる・チェックアウトするのは別スレッド（UI を止めない）。"""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from core.diag import swallow as _swallow
from core.i18n import tr


def _texts():
    return {
        "co": tr("チェックアウトして上書き", "Check out and replace"),
        "rw": tr("書き込み可能にして上書き", "Make writable and replace"),
        "unro": tr("読み取り専用を解除して上書き", "Clear read-only and replace"),
        "no": tr("中止", "Cancel"),
    }


def _provider():
    try:
        from core.integrations import get_manager
        return next((x for x in get_manager().providers if getattr(x, "key", "") == "p4"), None)
    except Exception as _e:
        _swallow(_e, "ui/overwrite_guard.py _provider")
        return None


def _run_bg(owner, work, done):
    from ui.main_window_dcc import _UiCall
    call = _UiCall(done, owner.__dict__.setdefault("_ow_calls", []))

    def _go():
        try:
            res = (work(), None)
        except Exception as e:
            res = (None, e)
        call.sig.emit(res)
    threading.Thread(target=_go, daemon=True, name="mfm-overwrite-check").start()


def _each(fn, items, ov, text):
    """items を並行に処理（順番は保つ）。複数なら «3/20» を出す。"""
    n, done = len(items), []

    def one(x):
        r = fn(x)
        done.append(1)
        if n > 1:
            ov.set_state(text, pct=len(done) * 100 // n)
        return r
    ov.set_state(text, pct=0 if n > 1 else None)
    with ThreadPoolExecutor(max_workers=min(6, n)) as ex:
        return list(ex.map(one, items))


def summary(files, states, has_p4):
    """聞く文（主文, 補足）と、チェックアウトできるファイルの一覧。"""
    from core import save_target_guard as sg
    T = sg.note_texts()
    able = [p for p, st in zip(files, states)
            if "co" in sg.choice_keys(st, has_p4) and not sg.disabled_keys(st)]
    if len(files) == 1:
        main, extra = sg.status_lines(states[0], has_p4, T)
        return os.path.basename(files[0]) + "\n" + main, extra, able
    main = tr("上書き先の %d ファイルが読み取り専用です。", "%d files to replace are read-only.") % len(files)
    others = [(p, st) for p, st in zip(files, states) if sg.disabled_keys(st)]
    rest = len(files) - len(able) - len(others)
    lines = []
    if able:
        lines.append(tr("チェックアウトできる: %d", "Can be checked out: %d") % len(able))
    if others:
        users = sorted({o.split("@", 1)[0] for _p, st in others for o in st.get("others") or []})
        lines.append(tr("他のユーザーがチェックアウト中: %d", "Checked out by others: %d") % len(others)
                     + ("（%s）" % ", ".join(users) if users else ""))
    if rest:
        lines.append(tr("Perforce 管理外など: %d", "Not in Perforce, etc.: %d") % rest)
    if able and len(able) < len(files):
        lines.append(tr("チェックアウトできない分は書き込み可能にします。",
                        "The others are made writable."))
    return main, "\n".join(lines), able


def ensure_writable(panel, pairs, proceed, cancelled):
    """pairs = [(元, 先)] の上書きを始めてよい状態にしてから proceed(許可したファイル) を呼ぶ。
    読み取り専用が無ければ何も聞かない。中止なら cancelled()。"""
    pairs = list(pairs)
    if not pairs:
        proceed([])
        return
    from core import file_locks
    from core import save_target_guard as sg
    from core.file_operations import overwrite_targets
    from ui import main_window_dcc as mwd
    from ui.busy_overlay import BusyOverlay
    win = panel.window()
    title = tr("上書きの確認", "Replace check")
    token = file_locks.acquire([d for _s, d in pairs], title)
    t = _texts()
    prov = _provider()

    def _busy(text):
        return BusyOverlay(win, text, block=False, delay_ms=300)

    def _finish(ok, granted=()):
        file_locks.release(token)
        proceed(list(granted)) if ok else cancelled()

    def _look(ov):
        files = [p for p in overwrite_targets(pairs) if sg.needs_fix(p)]
        if not files:
            return [], [], False
        has_p4 = bool(sg.p4_edit_cmd(prov, files[0]))
        states = _each(lambda p: sg.run_fstat(sg.p4_fstat_cmd(prov, p), p), files, ov,
                       tr("Perforce を確認中", "Checking Perforce")) if has_p4 else [None] * len(files)
        return files, states, has_p4

    def _looked(res):
        ov.stop()
        got, err = res
        if err is not None:
            _swallow(err, "ui/overwrite_guard.py _look")
            _finish(True)            # 調べられないだけで止めない（従来どおり上書き）
            return
        files, states, has_p4 = got
        if not files:
            _finish(True)
            return
        main, info, able = summary(files, states, has_p4)
        if len(files) == 1:
            keys = sg.choice_keys(states[0], has_p4)
        else:
            keys = ["co", "rw", "no"] if has_p4 else ["unro", "no"]
        _ask(main, info, keys, [] if able else ["co"], files, able)

    def _ask(main, info, keys, off, files, able):
        def _chosen(ans):
            if ans == t["co"] and able:
                ov2 = _busy(tr("チェックアウト中", "Checking out"))

                def _co():
                    return [r for r in _each(
                        lambda p: (p,) + tuple(sg.run_p4_edit(sg.p4_edit_cmd(prov, p), p)),
                        able, ov2, tr("チェックアウト中", "Checking out")) if not r[1]]

                def _co_done(res):
                    ov2.stop()
                    bad, err = res
                    if err is not None or bad:
                        why = str(err) if err is not None else (bad[0][2] or "-")
                        n = len(able) if err is not None else len(bad)
                        _ask(sg.texts()["co_fail"] + ("（%d）" % n if n > 1 else ""),
                             why[:300], ["rw", "no"], [], files, [])
                        return
                    _open([p for p in files if p not in able], files)
                _run_bg(panel, _co, _co_done)
            elif ans in (t["rw"], t["unro"]):
                _open(files, files)
            else:
                _finish(False)
        mwd.ask_choice(panel, main, info, [t[k] for k in keys], _chosen,
                       disabled=[t[k] for k in off if k in keys])

    def _open(todo, files):
        for p in todo:
            if sg.needs_fix(p):
                ok, err = sg.make_writable(p)
                if not ok:
                    mwd.ask_choice(panel, os.path.basename(p) + "\n" + sg.texts()["rw_fail"],
                                   err, [t["no"]], lambda _a: _finish(False))
                    return
        _finish(True, files)

    ov = _busy(tr("上書き先を確認中", "Checking the destination"))
    _run_bg(panel, lambda: _look(ov), _looked)


def after_replace(granted):
    """上書きした後に呼ぶ（別スレッド）。元が読み取り専用だとその属性ごと写るので、
    チェックアウトした・書き込み可能にしたファイルは書き込める状態にそろえる。"""
    from core import save_target_guard as sg
    for p in granted or []:
        if sg.needs_fix(p):
            sg.make_writable(p)


def refresh_status(granted):
    """チェックアウトの印をすぐ更新する。"""
    if not granted:
        return
    try:
        from core.integrations import get_manager
        for d in {os.path.dirname(p) for p in granted}:
            get_manager().request_status(d, force=True)
    except Exception as _e:
        _swallow(_e, "ui/overwrite_guard.py refresh_status")
