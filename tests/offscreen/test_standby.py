# -*- coding: utf-8 -*-
"""Maya の裏起動（2026-12-26）。Maya は使わず、偽の Host の相手（_standby_world）で確かめる。

* 既定はオフ。オンの間だけ 1 つ待たせ、オフ・終了で消える
* 開くのは必ず 1 回。開き始める前に駄目なら普通の起動を 1 回、後なら «もう一度開く»
* 続けて 2 つ開いても、2 つ目が 1 つ目の Maya へ入らない
"""
import os

from _common import QTest, find_item_wait, finish, run, sm, tmpdir
from core.compat import Qt
from _standby_world import OPENED, World

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def until(fn, sec=8.0):
    import time
    end = time.monotonic() + sec
    while time.monotonic() < end and not fn():
        QTest.qWait(20)
    return bool(fn())


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    from core import standby
    standby.close()
    finish(not fails)


def _step():
    import plsstandby
    from plsstandby import host as hostmod
    from core import maya_bridge as mb, maya_version as mv, standby as sb
    from core.compat import QMessageBox
    from ui import main_window_dcc as mwd
    from ui.main_window import MainWindow
    from ui.maya_standby import StandbyCtl
    hostmod.SETTLE = 0.05
    hostmod.REFILL = 0.05
    hostmod.BACKOFF = (0.3, 0.3, 0.3)
    hostmod.GONE = 0.3

    base = tmpdir()
    world = World(base)
    real_host = plsstandby.Host
    made = []

    def Host(log=None):
        made.append(real_host(base=base, win=world, log=log, tick=0.02))
        return made[-1]
    plsstandby.Host = Host

    normal, sent, up, asked = [], [], set(), []
    plugs, PLUGS = [], "'MFMPLUGS:[]'"          # «使えるプラグイン» を聞かれたポート

    def launch_maya(inst, file_path=None, extra_args=None, command_port=None, clean_env=True, env_extra=None,
                    wrapper="", creationflags=0, hidden=False):
        if env_extra and "PLSSTANDBY_ID" in env_extra:
            assert command_port is None, "待機中の Maya でポートを開いた"
            pid = world.launch(env_extra, creationflags, hidden)
        else:
            pid = world.normal()
            normal.append((pid, command_port))
        return type("P", (), {"pid": pid, "poll": lambda self: None})()

    class Bridge(mb.MayaBridge):
        def is_connected(self, timeout=0.3):
            return self.port in up

        def send_python(self, code, timeout=6.0, tag=""):
            if code == PLUGS:
                plugs.append(self.port)
                return True, "MFMPLUGS:[]"
            sent.append((self.port, code))
            return True, "ok"

    mv.launch_maya = mwd.launch_maya = launch_maya
    mwd.MayaBridge = Bridge
    base_port = mb.PORT_RANGE[0]
    mwd.free_port_and_present = lambda host="", reserved=(): (
        next(p for p in mb.PORT_RANGE if p not in up and p not in reserved), set(up))
    from core import dcc_target as dt
    dt.born = lambda pid: 1 if world.procs.get(pid, {}).get("alive") else 0
    sb.shown_windows = world.windows

    def table(*_a):
        """番号を開いている Maya（起動した時に渡した番号）。"""
        who = {q["port"]: p for p, q in world.procs.items() if q.get("port")}
        who.update({port: p for p, port in normal})
        return {p: who.get(p, 0) for p in up}
    mb.listening_ports = table
    mwd.scan_ports = lambda *a, **k: ([], [])
    answer = [QMessageBox.Yes]

    def question(_p, title, text, *a):
        asked.append(title)
        return answer[0]
    QMessageBox.question = staticmethod(question)
    choices = []
    mwd.ask_choice = lambda _w, text, info, buttons, cb, disabled=(): choices.append((text, info, buttons, cb))

    w = MainWindow(sm)
    w._maybe_offer_maya_bridge = lambda: None
    first = (w._dcc_hdr.standby_chip.isHidden(), w._dcc_hdr.standby_chip._key)
    w._bridge_notify.installs.disconnect()   # この PC に入っている Maya で、途中で置き替えない
    w.show()
    w._bridge = Bridge(base_port)
    ctl = w._standby
    from pathlib import Path
    inst = [mv.MayaInstallation(v, Path("C:/x/%s/bin/maya.exe" % v)) for v in (2027, 2026)]
    w._maya_installs = list(reversed(inst))
    from _standby_world import used_before
    used_before(2026, 2027)
    w._maya_inst = inst[0]
    w._populate_version_combos()
    chip = w._dcc_hdr.standby_chip

    def expr(name):
        return "__import__('_standby_world').opened(%r)" % name

    def do_open(name):
        return w._maya_send_or_prompt(expr(name), "開く " + name, log=None, opens=True)

    def state():
        return sb.host().state()

    def ready():
        return until(lambda: sb.host(False) is not None and state()["state"] == "ready")

    # ── オフが既定 ──
    check(first == (False, "off"), "起動した直後から、オンにするボタンが出ている %r" % (first,))
    check(not ctl.on() and not made and chip._key == "off", "既定はオフで、何も作らない")
    check(ctl.open("x") is False, "オフの時は普通の起動へ")

    # ── オンにする: 連携の確認 ──
    answer[0] = QMessageBox.No
    check(ctl.set_enabled(True) is False and not ctl.on() and len(asked) == 1
          and not mb.is_module_installed(), "連携が無い時は 1 回聞き、いいえならオフのまま・書き換えない")
    answer[0] = QMessageBox.Yes
    check(ctl.set_enabled(True) is True and len(asked) == 2 and mb.module_snippet_version() == mb.STANDBY_SNIPPET,
          "はいなら連携を更新してオン")
    check(ready() and world.hidden() == [state()["pid"]], "1 つだけ裏で待つ")
    check(world.flags[-1] == (hostmod.BELOW_NORMAL, True), "優先度を下げ、窓を出さずに起動する")
    ctl.refresh()
    check(chip.isVisible() and chip._texts[0].startswith("4.2 GB") and chip._texts[0].endswith("%"),
          "印に負荷が出る（%s）" % chip._texts[0])
    check("2027" in chip.toolTip() and "5.1 GB" in chip.toolTip(), "説明に版とメモリ")
    ctl.set_enabled(False)
    check(until(lambda: not world.hidden()) and chip._key == "off", "オフで裏は消え、オンにするボタンへ戻る")
    n = len(asked)
    ctl.set_enabled(True)
    check(len(asked) == n and ready(), "連携が新しければ聞かない")

    # ── 開く: 準備済み ──
    p1, n = state()["pid"], len(asked)
    check(do_open("a.ma") and until(lambda: OPENED == [(p1, "a.ma")]), "待っていた Maya で開く")
    check(len(asked) == n and not normal, "起動の確認は出さず、普通の起動もしない")
    check(w._bridge.port == world.procs[p1]["port"], "接続先はその Maya のポート")
    check(until(lambda: not sb.JOBS) and ready() and state()["counts"] == {"ready": 1, "preparing": 0, "in_use": 1},
          "次の 1 つを用意し、使用中 1 と数える")

    # ── つながっている Maya があれば、今までどおりそこへ送る ──
    up.add(w._bridge.port)
    do_open("b.ma")
    check(until(lambda: len(sent) == 1) and len(OPENED) == 1, "使用中の Maya へ送る動きは変わらない")
    up.clear()

    # ── 続けて 2 つ開く。1 つ目が読み込み中でポートは開いている ──
    world.slow_open = 1.0
    del OPENED[:], sent[:]
    p2 = state()["pid"]
    do_open("c.ma")
    until(lambda: world.procs[p2]["port"])
    port2 = world.procs[p2]["port"]
    up.add(port2)
    n = len(asked)
    do_open("d.ma")
    check(len(asked) == n + 1 and len(normal) == 1 and normal[0][1] != port2,
          "2 つ目は別の Maya を起動する（番号も別）")
    w._maya_send_or_prompt(expr("tex.fbx"), "インポート", log=None)
    up.add(normal[0][1])
    check(until(lambda: any("d.ma" in c for _p, c in sent)), "2 つ目を送る")
    until(lambda: not sb.JOBS, 12)
    check([p for p, c in sent if "d.ma" in c] == [normal[0][1]], "2 つ目は自分の Maya へだけ入る")
    check(OPENED == [(p2, "c.ma")], "1 つ目の Maya には 1 つ目だけ %r" % (OPENED,))
    check([p for p, c in sent if "tex.fbx" in c] == [normal[0][1]], "後からのインポートは今の接続先へ、開いた後に 1 回")
    up.clear()
    world.slow_open = 0.0

    # ── 同じ物の連打 ──
    ready()
    del OPENED[:]
    world.slow_open = 0.4
    log = ("開く", "C:/x/e.ma")
    from core import dcc_log
    real_wrap, dcc_log.wrap_maya = dcc_log.wrap_maya, lambda code, *a, **k: code
    k = len(normal)
    for _i in range(3):
        w._maya_send_or_prompt(expr("e.ma"), "開く e.ma", log=log, opens=True)
    until(lambda: not sb.JOBS)
    dcc_log.wrap_maya = real_wrap
    world.slow_open = 0.0
    check([x for _p, x in OPENED] == ["e.ma"] and len(normal) == k, "同じ物の連打は 1 回だけ開く")

    # ── 起動ボタンの連打 ──
    ready()
    k, m = len(normal), len(world.launched)
    btn = w._dcc_hdr.launch_btn
    world.deaf = True                                   # 窓がまだ出ない間
    p0 = state()["pid"]
    w._launch_maya()
    check(btn.text() == "0" and "起動中" in btn.toolTip(), "押した処理の中で «起動中» に変わる（%s）" % btn.text())
    for _i in range(5):
        w._launch_maya()
    QTest.qWait(1300)
    check(btn.text() in ("1", "2") and len(normal) == k and p0 in sb.MINE, "経過の秒数が進み、連打で 2 つ立ち上げない（%s）" % btn.text())
    world.deaf = False
    check(until(lambda: btn.text() == "" and not w._launching.busy("maya"), 3) and p0 not in sb.MINE, "窓が出たら元のボタンに戻る（%r %r %r）" % (btn.text(), w._launching._runs, sb.MINE))
    until(lambda: not sb.JOBS)

    # ── 呼んでも窓が出ない: 取り消してから普通に起動し、二重には開かない ──
    ready()
    del OPENED[:], sent[:]
    k, p0, was = len(normal), state()["pid"], StandbyCtl._patience
    StandbyCtl._patience = staticmethod(lambda how, s: 0.5)
    world.deaf = True
    do_open("late.ma")
    check(until(lambda: len(normal) == k + 1, 4), "待つ秒数を過ぎたら普通の起動へ替わる")
    world.deaf = False
    up.add(normal[-1][1])
    check(until(lambda: any("late.ma" in c for _p, c in sent)) and not OPENED and not world.procs[p0]["alive"],
          "替えた後は、普通に起動した Maya でだけ開く")
    up.clear()
    until(lambda: not sb.JOBS)
    # 取り消せない（もう開き始めた）時は、起動を重ねない
    ready()
    del OPENED[:]
    k, real_cancel = len(normal), sb.host().cancel
    sb.host().cancel = lambda n: False
    world.deaf = True
    do_open("keep.ma")
    QTest.qWait(1200)
    check(len(normal) == k, "取り消せない時は普通の起動を重ねない")
    world.deaf = False
    check(until(lambda: [x for _p, x in OPENED] == ["keep.ma"]), "その Maya で 1 回だけ開く")
    sb.host().cancel = real_cancel
    StandbyCtl._patience = staticmethod(was)
    until(lambda: not sb.JOBS)
    check(was("handed", {}) == 5.0 and was("adopted", {"last_prep": 16.0, "elapsed": 11.0}) == 20.0
          and was("adopted", {"last_prep": 16.0, "elapsed": 90.0}) == 15.0 and was("adopted", {}) == 60.0, "待つ秒数の決め方")

    # ── 準備の途中で開く ──
    ready()
    ctl.set_enabled(False)
    until(lambda: not world.hidden())
    world.hold_prep = True
    ctl.set_enabled(True)
    until(lambda: state()["state"] == "preparing" and state()["pid"])
    p3, k = state()["pid"], len(normal)
    del OPENED[:]
    btn = w._dcc_hdr.launch_btn
    f_ok, f_btn = do_open("f.ma"), (w._launching.busy("maya"), btn.text())
    check(f_btn[0] and f_btn[1], "«開く» でも、押した処理の中で起動ボタンが «輪 + 秒数» に変わる（%r）" % (f_btn,))
    check(f_ok and until(lambda: world.procs[p3]["shown"]) and not OPENED, "準備中の Maya を前に出す")
    world.hold_prep = False
    check(until(lambda: OPENED == [(p3, "f.ma")]) and len(normal) == k, "続きから使い、開くのは 1 回")
    until(lambda: not sb.JOBS)

    # ── 開き始める前に落ちた: 普通の起動を 1 回だけ ──
    ready()
    del OPENED[:], sent[:]
    p4, k, n = state()["pid"], len(normal), len(asked)
    world.deaf = True
    do_open("g.ma")
    world.procs[p4]["alive"] = False
    check(until(lambda: len(normal) == k + 1), "普通の起動へ")
    world.deaf = False
    up.add(normal[-1][1])
    check(until(lambda: any("g.ma" in c for _p, c in sent)) and len(asked) == n and not choices, "聞かずに続きを送る")
    QTest.qWait(500)
    check(len(normal) == k + 1 and len([1 for _p, c in sent if "g.ma" in c]) == 1 and not OPENED, "どちらも 1 回だけ")
    up.clear()

    # ── 開き始めた後に落ちた: 自動で開き直さない ──
    ready()
    world.crash_on = {"h.ma"}
    del OPENED[:]
    k = len(normal)
    do_open("h.ma")
    check(until(lambda: len(choices) == 1) and len(normal) == k and len(OPENED) == 1, "知らせるだけで開き直さない")
    world.crash_on = set()
    ready()
    choices[0][3](choices[0][2][0])
    check(until(lambda: [x for _p, x in OPENED] == ["h.ma", "h.ma"]), "«もう一度開く» で 1 回開く")
    until(lambda: not sb.JOBS)
    ready()
    world.error_on = {"i.ma"}
    do_open("i.ma")
    check(until(lambda: len(choices) == 2) and "壊れたファイル" in choices[1][1], "開けなかった理由を出す")
    until(lambda: not sb.JOBS)

    # ── 落ちた分は数から減る ──
    ready()
    c0 = state()["counts"]["in_use"]
    alive = [p for p, d in world.procs.items() if d["alive"] and d.get("shown")]
    world.procs[alive[0]]["alive"] = False
    check(state()["counts"]["in_use"] == c0 - 1, "使用中の Maya が落ちたら 1 減る")
    p5 = state()["pid"]
    world.procs[p5]["alive"] = False
    check(until(lambda: state()["pid"] not in (None, p5)) and world.hidden() == [state()["pid"]]
          and ready(), "待機中の物が落ちたら作り直す")

    # ── 版の切り替え ──
    p6 = state()["pid"]
    i = [str(w._maya_combo.itemData(j).version) for j in range(w._maya_combo.count())].index("2026")
    w._maya_combo.setCurrentIndex(i)
    check(until(lambda: state()["pid"] not in (None, p6) and state()["state"] == "ready")
          and state()["version"] == "2026" and not world.procs[p6]["alive"], "選んだ版で待たせ直す")
    p7 = state()["pid"]
    w._populate_version_combos()
    w._on_settings_changed()
    QTest.qWait(300)
    check(state()["pid"] == p7, "条件が同じなら作り直さない")
    w._sm.set("maya_extra_args", "-noAutoloadPlugins", save=False)
    w._on_settings_changed()
    check(until(lambda: state()["pid"] not in (None, p7) and state()["state"] == "ready"), "引数が変われば作り直す")
    w._sm.set("maya_extra_args", "", save=False)
    w._on_settings_changed()

    # ── 呼び出しは «押した処理の中» で行う（後回しにすると最前面へ出せない）──
    pressing, calls = [False], []
    h = sb.host()
    real_open = h.open

    def spy(*a, **k):
        import threading
        calls.append((pressing[0], threading.current_thread() is threading.main_thread()))
        return real_open(*a, **k)
    h.open = spy

    def press(fn):
        pressing[0] = True
        try:
            fn()
        finally:
            pressing[0] = False
    ready()
    ctl._pressed = 0.0
    press(lambda: QTest.mouseClick(w._dcc_hdr.launch_btn, Qt.LeftButton))
    check(calls == [(True, True)], "起動ボタン: クリックの処理の中で呼ぶ %r" % calls)
    until(lambda: not sb.JOBS)
    scene = os.path.join(tmpdir(), "場面 1.ma")
    open(scene, "w").close()
    b = w._browser
    w.resize(1400, 700)
    b.navigate_to(os.path.dirname(scene))
    QTest.qWait(3000)
    world.run_code = False
    for cleanup in (False, True):
        ready()
        del calls[:]
        w._sm.set("single_click_action", "open", save=False)
        w._sm.set(w.STALE_CHECK_KEY, cleanup, save=False)
        cv, rect, _i = find_item_wait(b, "場面 1.ma", 6000)
        press(lambda: QTest.mouseClick(cv.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center()))
        check(calls == [(True, True)], "一覧のファイル: クリックの処理の中で呼ぶ（点検 %s）%r" % (cleanup, calls))
        until(lambda: not sb.JOBS)
    w._sm.set("single_click_action", "none", save=False)
    w._sm.set(w.STALE_CHECK_KEY, False, save=False)
    h.open = real_open
    world.run_code = True

    # ── シーンクリーンアップ: 呼び出した Maya に聞き、開く前にいつもの点検と確認を通す ──
    from core import dcc_log, stale_plugins as sp
    from ui import maya_standby as msb, stale_plugin_dialog as spd
    sp.AVAIL_CODE = msb.AVAIL_CODE = PLUGS
    dcc_log.wrap_maya = lambda code, *a, **k: code
    w._maya_open = lambda p: w._maya_send_or_prompt(expr(Path(p).name), "開く", log=("開く", p), opens=True)
    shown, pick = [], [spd.SKIP]

    class Dlg:
        def __init__(self, info, kind, **k):
            self.choice = pick[0]
            shown.append((kind, info["top"], list(OPENED), len(sent)))

        def setWindowFlag(self, f, on):
            shown[-1] += (f == Qt.WindowStaysOnTopHint and on,)

        def exec(self): pass
        def registration(self): return {}, {}
    spd.StalePluginDialog = Dlg
    folder = tmpdir()

    def scene_of(name, plug=""):
        p = os.path.join(folder, name)
        with open(p, "w") as f:
            f.write('//Maya ASCII 2027 scene\nrequires maya "2027";\n'
                    + ('requires "%s" "1.0";\n' % plug if plug else "") + 'currentUnit -l centimeter;\n')
        return p
    w._sm.set(w.STALE_CHECK_KEY, True, save=False)

    def fresh():
        until(lambda: not sb.JOBS)
        ready()
        up.clear()
        ctl._pressed = 0.0
        del OPENED[:], sent[:], shown[:], plugs[:]
        return state()["pid"]

    def opens(name):
        return [p for p, c in sent if name in c]

    def adopted(pid):
        """その Maya のポートが開いた事にする。"""
        until(lambda: world.procs[pid]["port"])
        up.add(world.procs[pid]["port"])
        return world.procs[pid]["port"]
    p, k = fresh(), len(normal)
    w._dcc_open(scene_of("ok.ma"))
    port = adopted(p)
    check(until(lambda: opens("ok.ma")) and opens("ok.ma") == [port] and not shown and not OPENED,
          "点検: 問題が無ければ窓を出さず、その Maya で 1 回開く")
    p = fresh()
    w._dcc_open(scene_of("bad.ma", "zzNoSuchPlug"))
    port = adopted(p)
    check(until(lambda: shown) and shown[0][0] == "open" and shown[0][1] == ["zzNoSuchPlug"]
          and shown[0][2:4] == ([], 0) and shown[0][4], "点検: 開く前に、いつもの確認を手前に出す %r" % shown)
    check(until(lambda: opens("bad.ma")) and opens("bad.ma") == [port] and not OPENED, "点検: 答えた後に 1 回開く")
    p = fresh()
    pick[0] = None
    w._dcc_open(scene_of("no.ma", "zzNoSuchPlug"))
    adopted(p)
    until(lambda: shown)
    QTest.qWait(400)
    check(len(shown) == 1 and not sent and not OPENED and world.procs[p]["alive"], "点検: キャンセルなら開かない")
    check(len(normal) == k, "点検: どれも普通の起動はしない")
    pick[0] = spd.SKIP

    # 開いている途中で落ちた時（点検の後に送った «開く»）
    p, n = fresh(), len(choices)
    w._dcc_open(scene_of("die.ma"))
    adopted(p)
    until(lambda: opens("die.ma"))
    world.procs[p]["alive"] = False
    check(until(lambda: len(choices) == n + 1, 4) and len(opens("die.ma")) == 1 and len(normal) == k,
          "点検: 開いている途中で落ちたら知らせ、自動では開き直さない")

    # 裏起動がオフ: 普通に起動して開く時も同じ点検を通す
    fresh()
    ctl.set_enabled(False)
    until(lambda: not world.hidden())
    w._last_launch = None                      # 直前の起動からの間隔で止められないように
    w._dcc_open(scene_of("off.ma", "zzNoSuchPlug"))
    check(len(normal) == k + 1 and not shown, "オフ: 今までどおり起動し、点検は Maya が立ち上がってから（%d・%r）" % (len(normal) - k, shown))
    up.add(normal[-1][1])
    check(until(lambda: opens("off.ma"), 15) and [s[0] for s in shown] == ["open"]
          and opens("off.ma") == [normal[-1][1]], "オフ: 起動した Maya で点検してから 1 回開く")
    # つながっている Maya へは今までどおり（開く前に 1 回だけ点検）
    del sent[:], shown[:]
    until(lambda: mwd._dcc_pending_for(w, w._bridge.port) is None, 4)
    w._clear_dcc_pending(port=w._bridge.port)
    w._dcc_open(scene_of("on.ma", "zzNoSuchPlug"))
    check(until(lambda: opens("on.ma")) and len(shown) == 1 and not shown[0][4:], "接続中: 点検は 1 回だけ、窓の出し方も同じ")
    up.clear()
    w._sm.set(w.STALE_CHECK_KEY, False, save=False)
    dcc_log.wrap_maya = real_wrap
    ctl.set_enabled(True)
    ready()

    # ── 設定画面のスイッチ ──
    from ui.settings_dialog import SettingsDialog
    d = SettingsDialog(w._sm, parent=w)
    d.settings_changed.connect(w._on_settings_changed)
    check(d._standby_cb.isChecked(), "設定画面に今の状態が出る")
    d._standby_cb.setChecked(False)
    d._apply()
    check(not ctl.on() and until(lambda: not world.hidden()), "設定でオフにすると裏は消える")
    os.remove(mb.bridge_mod_path())
    answer[0] = QMessageBox.No
    d._standby_cb.setChecked(True)
    d._apply()
    check(not ctl.on() and not d._standby_cb.isChecked(), "連携の更新を断ると、スイッチもオフに戻る")
    answer[0] = QMessageBox.Yes
    d._standby_cb.setChecked(True)
    d._apply()
    check(ctl.on() and ready(), "設定でオンにできる")
    d.close()

    # ── 接続先の一覧: 窓が出ていない裏の Maya は載せず、選ばない ──
    ready()
    until(lambda: not w._scan_running.get("maya"))   # 前の読み直しの空の答えは、この後に届く事もある
    QTest.qWait(50)
    real_scan, real_owner, seen = mwd.scan_ports, dt.owner, []
    p, q = state()["pid"], world.normal()
    busy, free = base_port + 5, base_port + 6
    dt.owner = lambda port, *a: ({busy: p, free: q}.get(port), 1)
    mwd.scan_ports = lambda *a, **k: ([busy, free], [])
    w._bridge_notify.conn_list.connect(lambda items, dcc: seen.append([it[0] for it in items]))
    ctl.refresh()
    w._refresh_maya_connections()
    check(until(lambda: any(seen)) and all(x in ([], [free]) for x in seen), "見えない Maya は一覧に出さない %r" % seen[:3])
    mwd.scan_ports, dt.owner = real_scan, real_owner

    # ── メモリ不足 ──
    ctl.set_enabled(False)
    until(lambda: not world.hidden())
    world.commit = (3000, 200000)
    ctl.set_enabled(True)
    until(lambda: state()["reason"] == "low_memory")
    ctl.refresh()
    check(chip._texts[0].startswith("準備中 ") and "メモリの空き" in chip.toolTip(), "メモリ不足は準備中のまま、理由を説明に出す")
    k, n = len(normal), len(asked)
    do_open("j.ma")
    check(len(normal) == k + 1 and len(asked) == n + 1, "裏が無い時は、今までどおり聞いて普通に起動")
    del sb.JOBS[:]
    world.commit = (90000, 200000)
    check(ready(), "空きが戻れば、何もしなくても準備を始める")

    # ── 窓の作り直し（言語・テーマ）: Host は 1 つのまま、待機中の Maya も同じ ──
    p8 = state()["pid"]
    ctl2 = StandbyCtl(w)
    check(len(made) == 1 and state()["pid"] == p8, "窓を作り直しても、待機中の Maya は同じ")
    ctl2.deleteLater()

    # ── 終了 ──
    sb.close()
    check(not world.hidden() and sb.host(False) is None, "終了で裏は消える")
    check(world.max_hidden == 1, "裏は常に 1 つまで（最大 %d）" % world.max_hidden)
    shown = [d for d in world.procs.values() if d.get("shown") and d["alive"]]
    check(bool(shown), "渡した Maya は残る")


run(step, timeout=150000)
