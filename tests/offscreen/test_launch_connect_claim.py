# -*- coding: utf-8 -*-
"""r138: 起動した Maya / Blender へ接続を向ける（待たない）。

r152（2026-11-21）: 手順 10・11 を追加（複数 Maya で取り違えていた件）。

ユーザー指示 2026-10-08:
  「mayaとBlenderを起動した際には、最新で開いたものへコネクトを切り替えて
    ください。この挙動の実装により、managerが拘束されるようであれば、
    不採用になります。」

**拘束しないことが条件**なので待たない。起動時に «このポートに来るはず» と
いう予約だけ置き、検出は従来どおりワーカースレッドのスキャンに任せる。
UI はその結果（conn_list シグナル）を受けるだけ。

従来の不具合: 起動直後のスキャンでは新しい Maya のポートはまだ開いていない。
_on_conn_list は «現在の接続先が一覧に無い» と見て、**別の Maya へ勝手に
乗り換えて** bridge.set_port までしていた（＝起動した方へ送れない）。
"""
import time
from _common import *  # noqa: F401,F403
from _common import app, sm, finish, run, QTest

from ui.main_window import MainWindow

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def _settle(ms=120):
    QTest.qWait(ms)
    app.processEvents()


def _items(ports):
    """(port, label, identified, pid, dcc) の一覧を作る。"""
    return [(p, "Maya 2027 — scene (:%d)" % p, True, 1000 + p, "maya")
            for p in ports]


def s1():
    w = MainWindow(settings_manager=sm)
    w.resize(1100, 700)
    w.show()
    # r146: 起動 1 秒後の本物のポートスキャン（別スレッド）が、このテストの
    # 途中で «空の一覧» を返してコンボを組み替えることがあり、手順 5 で
    # 20261 の行が見つからず落ちていた（Linux で間欠）。走行中の印を
    # 立てておけばスキャンは始まらない（本体の重複防止ガードを使う）。
    w._scan_running["maya"] = True
    # 一覧に出した顔ぶれが、その番号を開いている事にする
    from core import dcc_target as _dt, maya_bridge as _tmb
    _dt.born = lambda pid: 1 if pid else 0          # 動いていない pid で一覧を組むため
    show = w._on_conn_list

    def listed(items, dcc=None):
        if dcc == "maya":
            _tmb.listening_ports = lambda: {it[0]: it[3] for it in items}
        show(items, dcc)
    w._on_conn_list = listed
    _settle(250)
    combo = w._conn_combo

    # ── 前提: 既に別の Maya が 1 つ繋がっている ──────────────────────
    w._bridge.set_port(20261)
    w._on_conn_list(_items([20261]), "maya")
    _settle()
    check(w._bridge.port == 20261, "前提: 20261 に繋がっている（%r）" % w._bridge.port)

    # ── 1) 起動 → 予約が立ち、bridge は新ポートを向く ────────────────
    NEW = 20299
    w._bridge.set_port(NEW)                 # _launch_maya がやるのと同じ
    w._claim_launched_port("maya", NEW)
    check(w._launch_claim("maya") == NEW,
          "起動したポートの予約が立つ（%r）" % w._launch_claim("maya"))
    t = w._launch_watch_timer
    check(t is not None and t.isActive(), "様子見のタイマーが回り始める")
    check(t.interval() >= 2000,
          "様子見の間隔が短すぎない（%dms）" % t.interval())

    # ── 2) **まだ来ていない間に、別の Maya へ乗り換えない** ───────────
    w._on_conn_list(_items([20261]), "maya")   # 新ポートはまだ出てこない
    _settle()
    check(w._bridge.port == NEW,
          "起動待ちの間に別の Maya へ乗り換えない（%r）" % w._bridge.port)
    check(combo.itemData(combo.currentIndex()) == NEW,
          "コンボも起動中のポートを指したまま（%r）"
          % combo.itemData(combo.currentIndex()))
    check("20299" in combo.currentText() or "起動中" in combo.currentText()
          or "starting" in combo.currentText(),
          "«起動中…» と分かる表示（%r）" % combo.currentText())

    # 1 つも見つからない時も同じ（«なし» と言い切らない）
    w._on_conn_list([], "maya")
    _settle()
    check(w._bridge.port == NEW, "1 つも見つからなくても乗り換えない")
    check(combo.isEnabled(), "起動待ちの間はコンボを殺さない")

    # ── 3) 来たら、そこへ切り替えて予約を終える ──────────────────────
    w._on_conn_list(_items([20261, NEW]), "maya")
    _settle()
    check(w._bridge.port == NEW, "起動した方へ繋がる（%r）" % w._bridge.port)
    check(combo.itemData(combo.currentIndex()) == NEW, "コンボも起動した方")
    check(w._launch_claim("maya") is None, "予約は片付く")
    check(not w._launch_watch_timer.isActive(), "様子見のタイマーも止まる")

    # ── 4) つないでいた Maya が消えても、別の Maya へ乗り換えない（2026-12-26）────
    w._on_conn_list(_items([20261]), "maya")
    _settle()
    check(w._bridge.who is None and combo.currentData() is None,
          "選んでいない Maya へは切り替えない（%r）" % combo.currentText())

    # ── 5) 手で選び直したら、予約よりユーザーの意思が勝つ ─────────────
    w._bridge.set_port(20299)
    w._claim_launched_port("maya", 20299)
    w._on_conn_list(_items([20261, 20299]), "maya")
    _settle()
    w._claim_launched_port("maya", 20299)      # もう一度予約を立てる
    for i in range(combo.count()):
        if combo.itemData(i) == 20261:
            combo.setCurrentIndex(i)
            break
    _settle()
    check(w._launch_claim("maya") is None,
          "手で選び直したら予約を捨てる（%r）" % w._launch_claim("maya"))
    check(w._bridge.port == 20261, "選んだ方へ繋がる（%r）" % w._bridge.port)

    # ── 6) 予約は期限切れで消える（起動に失敗しても詰まらない）────────
    w._claim_launched_port("maya", 20299)
    w._launch_claims["maya"]["until"] = time.monotonic() - 1
    check(w._launch_claim("maya") is None, "期限が来たら予約は消える")
    w._watch_launch_claims()
    check(not w._launch_watch_timer.isActive(),
          "予約が無くなれば様子見も止まる（回りっぱなしにしない）")

    # ── 7) 予約したポートには来ず、隣のポートで現れた（実機 2026-10-20）────
    # 閉じかけの前の Maya が :20261 を掴んだままだと、新しい Maya は
    # -command の commandPort :20261 に失敗して userSetup で :20262 を開く。
    # 予約は :20261 のまま «起動中…» で固まっていた。
    w._clear_launch_claim("maya")
    w._bridge.set_port(20261)
    w._on_conn_list(_items([20261]), "maya")      # 起動前の顔ぶれ: :20261 だけ
    _settle()
    w._bridge.set_port(20261)
    w._claim_launched_port("maya", 20261)         # 空きと見て :20261 を予約
    w._on_conn_list([], "maya")                   # 前の Maya が消えた
    _settle()
    check(w._bridge.port == 20261 and combo.isEnabled(), "待っている間は予約のまま")
    w._on_conn_list(_items([20262]), "maya")      # 隣のポートで新しい Maya が現れた
    _settle()
    check(w._bridge.port == 20262,
          "予約と違うポートでも «新しく現れた Maya» を起動した当人として採る（%r）"
          % w._bridge.port)
    check(combo.itemData(combo.currentIndex()) == 20262, "コンボもそちらを指す")
    check(w._launch_claim("maya") is None, "予約は片付く")
    check("起動中" not in combo.currentText() and "starting" not in combo.currentText(),
          "«起動中…» で固まらない（%r）" % combo.currentText())

    # ── 8) 起動前からいた Maya は «新しく現れた» とは見なさない ────────
    w._on_conn_list(_items([20261, 20262]), "maya")
    _settle()
    w._bridge.set_port(20263)
    w._claim_launched_port("maya", 20263)
    w._on_conn_list(_items([20261, 20262]), "maya")   # 顔ぶれは変わらない
    _settle()
    check(w._bridge.port == 20263 and w._launch_claim("maya") == 20263,
          "前からいる Maya へは乗り換えない（%r）" % w._bridge.port)
    # 同じポートでも PID が変わっていれば «新しい Maya»（再起動して同じポート）
    items = _items([20261, 20262])
    items[1] = (20262, "Maya 2027 — new (:20262)", True, 99999, "maya")
    w._on_conn_list(items, "maya")
    _settle()
    check(w._bridge.port == 20262 and w._launch_claim("maya") is None,
          "同じポートでも PID が変わった Maya は起動した当人として採る（%r）" % w._bridge.port)

    # ── 9) PID が分かっていれば、それが一番確か ───────────────────────
    w._on_conn_list(_items([20261, 20262]), "maya")
    _settle()
    w._bridge.set_port(20263)
    w._claim_launched_port("maya", 20263, pid=4242)
    items = _items([20261, 20262, 20265])
    items[2] = (20265, "Maya 2027 — mine (:20265)", True, 4242, "maya")
    w._on_conn_list(items, "maya")
    _settle()
    check(w._bridge.port == 20265, "PID が一致する Maya を採る（%r）" % w._bridge.port)

    # ── 10) r152（実機 2026-11-21）: 一覧の更新がまだ一度も終わっていない時 ──
    # Manager を起動してすぐ Maya を起動すると、«前回の一覧» は空。前から
    # 開いていた :20261 / :20262 を «新しく現れた» と取り違えて切り替えていた
    # （mfm_maya.log「予約 :20263 には来ず、新しく現れた :20262 を採る」）。
    w._clear_launch_claim("maya")
    w._last_conn_items = {}
    w._known_conns["maya"].clear()
    w._bridge.set_port(20263)
    w._claim_launched_port("maya", 20263, pid=7001, present={20261, 20262})
    w._on_conn_list(_items([20261, 20262]), "maya")      # 前からいた 2 台が答えた
    _settle()
    check(w._bridge.port == 20263 and w._launch_claim("maya") == 20263,
          "一覧が空でも、起動前から開いていた Maya へは乗り換えない（%r）" % w._bridge.port)
    items = _items([20261, 20262, 20263])
    items[2] = (20263, "Maya 2027 — 無題 (:20263)", True, 7001, "maya")
    w._on_conn_list(items, "maya")
    _settle()
    check(w._bridge.port == 20263 and w._launch_claim("maya") is None,
          "起動した Maya が来たらそこへ繋がる（%r）" % w._bridge.port)

    # 前回は応答できなかった（PID が分からない）Maya が後から答えても «新顔» ではない
    w._clear_launch_claim("maya")
    w._last_conn_items = {"maya": {20261: None}}
    w._bridge.set_port(20262)
    w._claim_launched_port("maya", 20262, pid=7101, present={20261})
    w._on_conn_list(_items([20261]), "maya")
    _settle()
    check(w._bridge.port == 20262 and w._launch_claim("maya") == 20262,
          "前回 PID が取れなかった Maya を起動した当人と見なさない（%r）" % w._bridge.port)

    # ── 11) 続けて 2 台起動: 1 台目を 2 台目と取り違えない ──────────────
    w._clear_launch_claim("maya")
    w._last_conn_items = {"maya": {20261: 1000 + 20261}}
    w._bridge.set_port(20262)
    w._claim_launched_port("maya", 20262, pid=7201, present={20261})   # 1 台目
    w._bridge.set_port(20263)
    w._claim_launched_port("maya", 20263, pid=7202, present={20261})   # 2 台目（1 台目はまだ）
    items = _items([20261, 20264])
    items[1] = (20264, "Maya 2027 — 1st (:20264)", True, 7201, "maya")  # 1 台目が隣に来た
    w._on_conn_list(items, "maya")
    _settle()
    check(w._bridge.port == 20263 and w._launch_claim("maya") == 20263,
          "先に起動した 1 台目へは乗り換えない（%r）" % w._bridge.port)
    items = _items([20261, 20264, 20263])
    items[1] = (20264, "Maya 2027 — 1st (:20264)", True, 7201, "maya")
    items[2] = (20263, "Maya 2027 — 2nd (:20263)", True, 7202, "maya")
    w._on_conn_list(items, "maya")
    _settle()
    check(w._bridge.port == 20263 and w._launch_claim("maya") is None,
          "最後に起動した Maya へ繋がる（%r）" % w._bridge.port)

    finish(not fails)


run(s1, delay=900)
