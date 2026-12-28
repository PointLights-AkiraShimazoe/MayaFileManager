# -*- coding: utf-8 -*-
"""ファイルを変える操作は全部、保存と同じチェックアウトの確認を通す（r162、r163 で全操作へ）。

ユーザー指示（2026-12-22）「保存という機能として他すべてが統一仕様である必要があります」。
上書きされるファイルが読み取り専用（Perforce で未チェックアウト等）なら、始める前に
まとめて 1 回だけ聞く:
    チェックアウトして上書き ／ 書き込み可能にして上書き ／ 中止

r163（ユーザー指示 2026-12-22）「ファイルの状態を変えようとしている操作で Perforce に関連
する場合は、すべて同様の操作をしてください」: 名前変更・一括リネーム・移動・削除・
読み取り専用の解除も ensure_changeable() で同じ確認を通す。**ファイルを変える操作を
足す時は、必ずここ（または MainWindow._ask_readonly_then）を通すこと。**
状態の判定・選択肢・文言は «シーンを保存» と同じ core/save_target_guard.py を使う。
調べる・チェックアウトするのは別スレッド（UI を止めない）。"""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from core.diag import swallow as _swallow
from core.i18n import tr


def _texts(verb="replace"):
    v = {"rename": tr("名前変更", "rename"), "move": tr("移動", "move"),
         "delete": tr("削除", "delete")}.get(verb)
    if v:
        return {"co": tr("チェックアウトして%s", "Check out and %s") % v,
                "rw": tr("書き込み可能にして%s", "Make writable and %s") % v,
                "unro": tr("読み取り専用を解除して%s", "Clear read-only and %s") % v,
                "no": tr("中止", "Cancel")}
    if verb == "attr":
        return {"co": tr("チェックアウト", "Check out"),
                "rw": tr("書き込み可能にする", "Make writable"),
                "unro": tr("読み取り専用を解除", "Clear read-only"),
                "no": tr("中止", "Cancel")}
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


def _states(prov, files, ov):
    """各ファイルの Perforce の状態（parse_fstat と同じ形）。多い時はフォルダ単位で聞く。"""
    from core import save_target_guard as sg
    text = tr("Perforce を確認中", "Checking Perforce")

    def one(p):
        return sg.run_fstat(sg.p4_fstat_cmd(prov, p), p)
    if len(files) <= 40 or not hasattr(prov, "fetch_status"):
        return _each(one, files, ov, text)
    dirs = sorted({os.path.dirname(p) for p in files})
    _each(lambda d: prov.fetch_status("", d), dirs, ov, text)

    def info(p):
        i = prov.file_info(p)
        if i is None:                       # 表記が違う等で引けない分だけ 1 件ずつ
            return one(p)
        return {"tracked": i["state"] != "untracked", "others": i["others"],
                "locked": bool(i["locked"]), "have": None, "head": None,
                "head_deleted": i["state"] == "deleted" and not i["action"]}
    return _each(info, files, ov, text)


def _read_only_under(paths):
    """paths（フォルダならその下も）の読み取り専用ファイル。別スレッドで呼ぶ。"""
    from core import save_target_guard as sg
    from core.file_operations import _is_reparse_dir
    out = []
    for p in paths:
        if os.path.isdir(p):
            if _is_reparse_dir(p):
                continue            # リンク自体の操作。リンク先のファイルは変わらない
            for cur, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if not _is_reparse_dir(os.path.join(cur, d))]
                out.extend(f for f in (os.path.join(cur, n) for n in files) if sg.needs_fix(f))
        elif sg.needs_fix(p):
            out.append(p)
    return out


class Granted(list):
    """proceed に渡す «許可したファイル»。p4 … Perforce への記録（r164。無ければ None）。"""
    p4 = None


def record_p4(granted, pairs, op=None):
    """手元の変更が済んだ後に呼ぶ（r164）。pairs = [(元, 先。削除なら None)]。
    op … Undo の記録（渡すと Ctrl+Z / Ctrl+Y で Perforce の記録も一緒に動く）。"""
    rec = getattr(granted, "p4", None)
    if rec is None or not pairs:
        return
    if op is not None:
        op.p4 = rec
    rec.submit("apply", list(pairs))


_OUTSIDE = set()         # リンク先まで調べて «Perforce の外» と分かったフォルダ


def _surely_outside(prov, paths) -> bool:
    """Perforce と関係ないと «すぐに» 分かるか（UI スレッドで呼ぶ。I/O なし＝覚えている
    答えだけを見る）。分からない時は False（別スレッドで調べる）。"""
    if prov is None or not getattr(prov, "p4", None) or not getattr(prov, "available", False):
        return True
    from core.integrations.base import norm
    known = getattr(prov, "_client_for_dir", None) or {}
    for p in paths:
        # フォルダは «その下» にワークスペースがあり得るので、必ず調べる側に回す…のは
        # 重いので、親フォルダの答えとルート一覧で決める
        k = norm(os.path.dirname(p))
        if known.get(k, None) != "" or k not in _OUTSIDE:
            return False
    key = [norm(p) for p in paths]
    for root_key, _n, _r in getattr(prov, "_clients", None) or []:
        if any(root_key.startswith(k) for k in key):
            return False
    return True


def _ws(prov, d):
    """フォルダのワークスペース（リンク越しでも。別スレッドで呼ぶ）。"""
    from core.integrations.base import norm
    from core.p4_record import client_for
    n = client_for(prov, d)
    if not n:
        _OUTSIDE.add(norm(d))
    return n


def ensure_changeable(panel, paths, verb, proceed, cancelled, block=False):
    """名前変更・移動・削除・読み取り専用の解除の前に呼ぶ（r163）。paths の中に Perforce
    管理下で未チェックアウトのファイルがあれば聞く。無関係なファイルでは聞かない
    （読み取り専用でも名前変更などは元々できるため）。"""
    paths = [p for p in paths if p]
    prov = _provider()
    if not paths or _surely_outside(prov, paths):
        proceed([])
        return
    _guard(panel, verb, paths, lambda: _read_only_under(paths), proceed, cancelled,
           only_tracked=True, block=block)


def guard_save(widget, path, proceed, declined=None):
    """1 つのファイルへの保存（読み取り専用なら «シーンを保存» と同じ窓で聞く。r163）。"""
    from core import save_target_guard as sg
    if sg.needs_fix(path):
        w = widget
        while w is not None:
            if hasattr(w, "_ask_readonly_then"):
                w._ask_readonly_then(path, proceed, declined=declined)
                return
            w = w.parent() if hasattr(w, "parent") else None
    proceed()


def summary(files, states, has_p4):
    """聞く文（主文, 補足）と、チェックアウトできるファイルの一覧。"""
    from core import save_target_guard as sg
    T = sg.note_texts()
    able = [p for p, st in zip(files, states)
            if "co" in sg.choice_keys(st, has_p4) and not sg.disabled_keys(st)]
    if len(files) == 1:
        main, extra = sg.status_lines(states[0], has_p4, T)
        return os.path.basename(files[0]) + "\n" + main, extra, able
    main = tr("%d 個のファイルが読み取り専用です。", "%d files are read-only.") % len(files)
    others = [(p, st) for p, st in zip(files, states) if sg.disabled_keys(st)]
    rest = len(files) - len(able) - len(others)
    lines = []
    if able:
        lines.append(tr("チェックアウトできる: %d", "Can be checked out: %d") % len(able))
    if others:
        users = sorted({o.split("@", 1)[0] for _p, st in others for o in st.get("others") or []})
        lines.append(tr("他のユーザーがチェックアウト中: %d（%s）", "Checked out by others: %d (%s)")
                     % (len(others), ", ".join(users)) if users else
                     tr("他のユーザーがチェックアウト中: %d", "Checked out by others: %d") % len(others))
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
    from core.file_operations import overwrite_targets
    _guard(panel, "replace", [d for _s, d in pairs], lambda: overwrite_targets(pairs),
           proceed, cancelled)


def _guard(panel, verb, places, collect, proceed, cancelled, only_tracked=False, block=False):
    from core import file_locks
    from core import save_target_guard as sg
    from ui import main_window_dcc as mwd
    from ui.busy_overlay import BusyOverlay
    win = panel.window()
    title = tr("チェックアウトの確認", "Checkout check")
    token = file_locks.acquire(list(places), title)
    t = _texts(verb)
    prov = _provider()

    def _busy(text):
        return BusyOverlay(win, text, block=block, delay_ms=300)

    record = only_tracked and verb in ("rename", "move", "delete")

    def _capture():
        """Perforce に記録するための «操作の前の状態»（r164。別スレッド）。"""
        try:
            for d in {os.path.dirname(p) for p in places}:
                _ws(prov, d)
            from core.p4_record import capture
            return capture(prov, places)
        except Exception as _e:
            _swallow(_e, "ui/overwrite_guard.py _capture")
            return None

    def _end(granted, rec):
        g = Granted(granted)
        g.p4 = rec
        file_locks.release(token)
        proceed(g)

    def _finish(ok, granted=()):
        if not ok:
            file_locks.release(token)
            cancelled()
        elif not record:
            _end(granted, None)
        else:
            ov3 = _busy(tr("Perforce を確認中", "Checking Perforce"))

            def _captured(res):
                ov3.stop()
                _end(granted, res[0])
            _run_bg(panel, _capture, _captured)

    def _look(ov):
        files = [p for p in collect() if sg.needs_fix(p)]
        if only_tracked:
            files = [p for p in files if _ws(prov, os.path.dirname(p))]
        if not files:
            return [], [], False
        has_p4 = bool(sg.p4_edit_cmd(prov, files[0]))
        if only_tracked and not has_p4:
            return [], [], False
        states = _states(prov, files, ov) if has_p4 else [None] * len(files)
        if only_tracked:
            both = [(p, st) for p, st in zip(files, states) if st is None or st.get("tracked")]
            files, states = [p for p, _s in both], [s for _p, s in both]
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
                        _ask(tr("%s（%d）", "%s (%d)") % (sg.texts()["co_fail"], n) if n > 1
                             else sg.texts()["co_fail"],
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

    ov = _busy(tr("確認中", "Checking"))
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
