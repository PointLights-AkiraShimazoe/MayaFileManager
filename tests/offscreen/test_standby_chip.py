# -*- coding: utf-8 -*-
"""裏起動の印（2026-12-28）。見せるのは «準備中 + 秒数» と «準備完了 + 負荷» の 2 つだけ。

部品（plsstandby）の状態のどの組み合わせでも、内部の状態の言葉を画面に出さず、待っている物は説明に書く。
0.1.7（step・retry_in・blocked が無い）と 0.1.8 のどちらの state() でも落ちない。Maya も本物の部品も使わない。
"""
import re

from _common import finish, run, sm
from core import standby as sb
from core.compat import QMenu

fails = []
LOAD = {"ws_mb": 1536, "private_mb": 1934, "cpu_percent": 0.2}
#: 画面から消した言葉（ユーザー指示 2026-12-28）
GONE = ("やり直し待ち", "一度普通に", "作り直す", "長引いて", "休止", "失敗", "Retrying", "Start once", "Rebuild",
        "Taking long\n", "Paused", "Failed")


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def st(state, reason="", **k):
    c = {"ready": int(state == "ready"), "preparing": int(state in ("preparing", "blocked")), "in_use": 1}
    return dict({"state": state, "reason": reason, "version": "2024", "elapsed": None, "last_prep": 14.0,
                 "counts": c, "load": None, "pid": None}, **k)


class Fake:
    def __init__(self):
        self.s, self.base = st("ready", load=LOAD), "."

    def state(self):
        return self.s

    def start(self, spec): pass
    def stop(self): pass

    def open(self, *a, **k):
        return {"result": "unavailable"}


def every():
    """部品が返し得る状態。"""
    yield {}
    for load in (None, LOAD):
        yield st("ready", load=load)
        for why in ("", "changed"):
            yield st("preparing", why, load=load, elapsed=3.0)
        for step in ("starting", "loading", "window", "settling", "slow", "知らない段", None):
            yield st("preparing", load=load, step=step, blocked=[], retry_in=None, elapsed=300.0)
        for names in (["ようこそ"], ["あ" * 500] * 9, ["?"]):
            yield st("blocked", load=load, step="answer", blocked=names, retry_in=280, elapsed=40.0)
    for why in ("", "none", "low_memory", "hold", "other", "backoff", "知らない理由"):
        yield st("waiting", why)
        yield st("paused", why, retry_in=5, step=None, blocked=[])
    for extra in ({}, {"blocked": ["x"]}, {"blocked": None}, {"retry_in": 3600, "step": None, "blocked": []}):
        yield st("failed", "failed", **extra)
        yield st("failed", "no_agent", **extra)


def step():
    try:
        _step()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("例外")
    finish(not fails)


def _step():
    from pathlib import Path
    from core import maya_version as mv
    from ui import maya_standby as ms
    from ui.main_window import MainWindow
    fake = Fake()
    sb.host = lambda make=True: fake
    sb.bridge_problem = lambda *a, **k: ""
    w = MainWindow(sm)
    w._maybe_offer_maya_bridge = lambda: None
    w._maya_inst = mv.MayaInstallation(2024, Path("C:/x/2024/bin/maya.exe"))
    w.show()
    ctl, chip = w._standby, w._dcc_hdr.standby_chip
    sm.set(sb.KEY, True)
    ctl.sync()
    ctl._show.stop()

    def show(s, waited=12.0, problem="", used=2):
        chip._at = None
        chip.show_state(s, problem, waited, used)
        return chip.text(), chip.toolTip(), bytes(chip.icon().pixmap(24, 24).toImage().constBits())

    for lang in ("ja", "en"):
        real, ms.tr = ms.tr, (lambda ja, en: ja) if lang == "ja" else (lambda ja, en: en)
        pics, bad = set(), []
        for s in every():
            for problem in ("", "none", "custom", "locked", "appdir"):
                t, tip, pic = show(s, problem=problem)
                pics.add(pic)
                v = ms._view(s, problem)
                want = {"ready": r"^(1\.5 GB[・ ·]+0%|)$", "cannot": "^$",
                        "preparing": "^準備中 12秒$" if lang == "ja" else "^Preparing 12s$"}[v]
                if not re.match(want, t) or any(g in t + "\n" + tip + "\n" for g in GONE) or len(tip.split("\n")) < 2 \
                        or len(tip) > 700 or (lang == "en" and re.search("[ぁ-んァ-ン]", tip.replace("あ", "").replace("ようこそ", ""))):
                    bad.append((s.get("state"), s.get("reason"), problem, t, tip))
        check(not bad, "%s: どの状態でも 2 つの見せ方だけで、理由は説明にある %r" % (lang, bad[:3]))
        check(len(pics) == 3, "%s: 印は 準備中・準備完了・使えない の 3 つだけ（%d）" % (lang, len(pics)))
        ms.tr = real
    check(show(st("preparing"), 65)[0] == "準備中 1分05秒", "1 分を過ぎても同じ見せ方で数え続ける")
    t, tip, _p = show(st("blocked", blocked=["ようこそ"], step="answer", retry_in=280))
    check("返事を待っています: ようこそ" in tip and "その窓が出ます" in tip and "4分40秒後" in tip, "窓が返事を待つ時は、する事を説明に出す")
    check("使用中の Maya 2 本" in tip and "裏の Maya 1 本" in tip, "数は実際の Maya の数")

    # 秒数は、準備完了でなくなった時から数える。失敗ややり直しを挟んでも 0 に戻らない
    import time
    fake.s = st("ready", load=LOAD)
    ctl.refresh()
    fake.s = st("failed", "failed", retry_in=60)
    ctl._since -= 100
    ctl.refresh()
    chip._at = None
    ctl.refresh()
    check(chip.text() == "準備中 1分40秒", "やり直しの間も続けて数える（%s）" % chip.text())

    # 最小化・コンパクトの間も数え、戻した瞬間に今の状態が出る
    sb.MINE.clear()
    w.showMinimized()
    fake.s = st("ready", load=LOAD, pid=4242)
    ctl.refresh()
    check(4242 in sb.MINE, "最小化の間も、裏の Maya を覚え続ける")
    w.showNormal()
    check(chip.text() == "" or "GB" in chip.text(), "戻した瞬間に今の状態が出る（%s）" % chip.text())

    # メニューはオン/オフだけ
    seen, pop = [], QMenu.popup
    QMenu.popup = lambda self, *a: seen.append(self)
    try:
        for problem in ("", "custom"):
            ctl.problem = problem
            ctl._menu()
    finally:
        QMenu.popup = pop
        ctl.problem = ""
    check([[a.text() for a in m.actions()] for m in seen] == [["裏起動"]] * 2, "メニューは «裏起動» のオン/オフだけ")
    for s, able in ((st("ready"), True), (st("preparing"), True), (st("blocked", blocked=["x"]), True), (st("failed", "failed"), False),
                    (st("paused", "backoff"), False), (st("failed", "no_agent"), False)):
        fake.s = s
        n = []
        fake.open = lambda *a, **k: n.append(1) or {"result": "unavailable"}
        check(ctl.open("x") is False and bool(n) == able, "%s %s: 裏を%s、駄目なら普通の起動へ" % (s["state"], s["reason"], "呼び" if able else "呼ばず"))
    sm.set(sb.KEY, False)
    ctl.sync()
    _off(w, ctl, chip, fake, ms)
    _long(ms)


def _off(w, ctl, chip, fake, ms):
    """オフの間は、同じ場所がオンにするボタンになる。1 回押すと、その場で «準備中» に変わる。"""
    import time
    from core import i18n
    from core.compat import QMenu, QMessageBox
    here = lambda: (chip.isVisible(), chip.isEnabled(), chip._texts[0], ctl.on())    # 狭い時は省くので、省く前の文を見る
    check(here() == (True, True, "", False) and "オンにする" in chip.toolTip().split("\n")[0] and not chip.icon().isNull(),
          "オフの間は、オンにするボタンが出ている %r" % (here(),))
    pic = lambda: bytes(chip.icon().pixmap(24, 24).toImage().constBits())
    off, edge, seen, pop = pic(), chip.geometry().right(), [], QMenu.popup
    QMenu.popup = lambda self, *a: seen.append(self)
    calls, fake.start = [], lambda spec: calls.append(spec)
    fake.s = st("waiting")
    try:
        t = time.perf_counter()
        chip.click()
        ms_ = (time.perf_counter() - t) * 1000
        check(here() == (True, True, "準備中 0秒", True) and len(calls) == 1 and not seen,
              "1 回押すと、すぐ «準備中» になる（%.0f ミリ秒、%r）" % (ms_, here()))
        check(pic() != off and chip.geometry().right() == edge, "印が替わり、右端は動かない")
        chip.click()
        check(ctl.on() and len(seen) == 1, "オンの間に押すと、今までどおりメニュー。すぐには止めない")
        seen[0].actions()[0].trigger()
        check(here() == (True, True, "", False) and pic() == off, "メニューでオフにすると、オンにするボタンへ戻る")
        # 連携が無くて «いいえ» と答えた時は、オフのまま
        prob, ask = sb.bridge_problem, QMessageBox.question
        sb.bridge_problem, QMessageBox.question = (lambda *a, **k: "none"), staticmethod(lambda *a, **k: QMessageBox.No)
        try:
            chip.click()
        finally:
            sb.bridge_problem, QMessageBox.question = prob, ask
        check(here() == (True, True, "", False), "連携を入れないと答えたら、オフのままで、ボタンも残る")
        # Maya が 1 つも無い
        inst, w._maya_inst = w._maya_inst, None
        ctl.refresh()
        chip.click()
        check(here() == (True, False, "", False) and "見つからない" in chip.toolTip() and pic() != off,
              "Maya が無い時は薄くし、理由を説明に出す")
        w._maya_inst = inst
        ctl.refresh()
        i18n.set_language("en")
        chip.show_off(True)
        check("Turn standby on" in chip.toolTip() and not re.search("[ぁ-んァ-ン]", chip.toolTip() + chip.accessibleName()), "英語の説明")
        i18n.set_language("ja")
        # コンパクト
        c = w._compact()
        ctl.refresh()
        check(ctl.now is None and c._puck._mark_view is None if c._puck is not None else ctl.now is None,
              "コンパクトのパックには、オフの間は印を出さない")
    finally:
        QMenu.popup = pop


def _long(ms):
    """普段より長い準備。段ごとの秒数を記録し、測った事だけを説明に出す。"""
    now, cpu, log = [100.0], [0, 0], []
    p = sb.Prep(log.append, lambda: now[0], lambda: tuple(cpu))

    def go(sec, s, busy=0.2):
        got = None
        for _ in range(int(sec * 2)):
            now[0] += 0.5
            cpu[0] += 50 * (1 - busy)
            cpu[1] += 50
            got = p.feed(dict(s, elapsed=now[0] - t0))
        return got
    t0 = now[0]
    idle, busy = {"cpu_percent": 0.0}, {"cpu_percent": 50.0}
    P = lambda step, load=busy, last=15.0: dict(st("preparing", step=step, load=dict(LOAD, **load), last_prep=last), pid=7)
    check(go(4, P("starting")) is None and go(30, P("loading")) is None, "普段の長さの間は、何も足さない")
    d = go(30, P("loading", idle), 0.2)
    check(d and d["step"] == "loading" and 58 < d["sec"] < 62 and d["pc"] is None and d["idle"], "長くなったら、今の段と秒数 %r" % (d,))
    tip = "\n".join(ms._told(P("loading"), waited=64, long=d)["tip"])
    check("いつもより" in tip and re.search("読み込んでいます（(59秒|1分00秒)）", tip) and "CPU をほとんど" in tip and "混んで" not in tip, "説明 %r" % tip)
    d = go(10, P("loading", busy), 0.95)
    check(d and 90 < d["pc"] < 100 and not d["idle"], "PC が混んでいる時だけ、そう出す %r" % (d,))
    check("PC が混んでいます（CPU 95%）" in "\n".join(ms._told(P("loading"), long=d)["tip"]), "混み具合の数字")
    sec = d["sec"]
    d = go(2, P("slow", busy))
    check(d["step"] == "loading" and d["sec"] > sec, "部品が slow と言っても、段の名前と秒数は続く")
    go(3, P("settling"))
    p.feed(dict(st("ready", load=LOAD), pid=7))
    check(len(log) == 2 and "普段より長い" in log[0] and "starting 4" in log[1] and "loading 7" in log[1] and "settling" in log[1],
          "記録は、長くなった時と済んだ時の 2 行 %r" % log)
    t0 = now[0]
    check(go(20, dict(P("loading"), pid=8)) is None, "次の準備は 0 から数える")
    p.feed({})
    check(len(log) == 2, "途中でやめた準備は、済んだと書かない")
    t0 = now[0]
    check(go(70, dict(P("loading", last=60.0), pid=9)) is None and go(60, dict(P("loading", last=60.0), pid=9)),
          "普段から長い環境では、前回の 2 倍まで長いと言わない")
    check(sb.Prep()._times() is not None, "この PC の混み具合を読める")


if __name__ == "__main__":
    run(step, timeout=60000)
