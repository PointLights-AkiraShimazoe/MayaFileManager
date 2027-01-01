# -*- coding: utf-8 -*-
"""Maya の裏起動の画面側（2026-12-26）。仕組みは core/standby.py と plsstandby/。

StandbyCtl   窓ごとに 1 つ。設定のオン/オフ、待機中の Maya の呼び出し、結果の見張り
StandbyChip  つながっている Maya の欄の左の印。オフの間は、1 回押すとオンになるボタン。オンの間に見せるのは
             «準備中 + 秒数» と «準備完了 + 負荷» の 2 つだけで、何を待っているかは説明（マウスオーバー）に書く
             （ユーザー指示 2026-12-28）

決まり:
* シーンを開くのは 1 回だけ。開き始める前に駄目だった時だけ、普通の起動を 1 回する。
  開き始めた後に落ちた時は自動で開き直さず、«もう一度開く» を出す。
* 結果待ちの起動（core.standby.JOBS）は、それぞれ自分のポートと PID を持つ。続けて 2 つ開いても、
  2 つ目が 1 つ目の Maya へ入らない。
"""
import time

from core import standby as sb
from core.compat import (QColor, QIcon, QMessageBox, QObject, QPainter, QPen, QPixmap, QSize, Qt, QTimer,
                         QToolButton, QtCore)
from core.diag import swallow as _swallow
from core.i18n import tr
from ui.tray import sync_all
from core.maya_bridge import quick_free_port
from core.own_theme import qss_vars
from core.stale_plugins import AVAIL_CODE, parse_avail
from core.ui_scale import dcss, dpx


class StandbyCtl(QObject):
    JOB_MS = 300
    SHOW_MS = 500
    PRESS_GUARD_SEC = 1.5            # 起動ボタンの連打
    SWITCH_MS = 300                  # 版・起動設定を替えてから用意し直すまで（続けて替える時に、毎回起動しない）
    LAUNCH_WAIT_SEC = 300.0          # 普通に起動した Maya につながるまで待つ秒数

    def __init__(self, win, chip=None):
        super().__init__(win)
        self._win, self._chip, self._pressed = win, chip, 0.0
        self.problem = ""
        self.now = None                      # 今の見せ方（_told の戻り値）
        self._prep = sb.Prep()
        self.watchers = []                   # 今の見せ方を受け取る人（通知領域のアイコン）
        self._looked = 0.0                   # Windows の起動が落ち着いたかを、最後に見た時
        self._since = time.monotonic()       # 準備完了でなくなった時（«準備中» の秒数の起点）
        self._jobs = QTimer(self)
        self._jobs.setInterval(self.JOB_MS)
        self._jobs.timeout.connect(self._poll)
        self._next = None                    # 替えた先の条件。用意し直すのを待っている間だけ
        self._switch = QTimer(self)
        self._switch.setSingleShot(True)
        self._switch.setInterval(self.SWITCH_MS)
        self._switch.timeout.connect(self._switched)
        self._show = QTimer(self)
        self._show.setInterval(self.SHOW_MS)
        self._show.timeout.connect(self.refresh)
        if chip is not None:
            chip.clicked.connect(self._pressed_chip)
        self.sync()
        if sb.JOBS:                  # 窓の作り直し（言語・テーマ）の前からの続き
            self._jobs.start()

    # ── オン/オフ ────────────────────────────────────────────
    def on(self) -> bool:
        return bool(self._win._sm.get(sb.KEY, False))

    def _spec(self):
        w = self._win
        if not w._maya_inst:
            return None
        return sb.make_spec(w._maya_inst, w._maya_launch_args(), w._maya_launch_env(),
                            w._maya_launch_wrapper())

    def sync(self, force=False):
        """今の設定と起動の条件に合わせる。同じ条件なら何もしない。"""
        try:
            spec = self._spec() if self.on() else None
            new = False
            self.problem = sb.bridge_problem(spec["version"], spec["key"]["env"]) if spec else ""
            if self.problem == "old":
                new = self._renew(spec)
            if self._next is not None and (spec is None or self.problem or force or spec["key"] != self._next["key"]):
                self._switch.stop()           # オフにした・元の版へ戻した・さらに替えた
                self._next = None
            if spec is None or self.problem:
                if sb.host(False) is not None:
                    sb.ask(sb.host().stop)
                sb.STARTED = None
            elif sb.SETTLE is not None and not force:
                pass                          # Windows と同時に開始した直後。落ち着いてから用意する（refresh が見る）
            elif sb.STARTED is not None and sb.STARTED != spec["key"] and not force:
                if self._next is None:
                    self._next, self._since = spec, time.monotonic()
                    self._switch.start()
            elif force or new or sb.STARTED != spec["key"]:
                sb.SETTLE = None
                sb.ask(lambda h=sb.host(): h.start(spec))
                sb.STARTED = spec["key"]
                self._since = time.monotonic()
        except Exception as _e:
            _swallow(_e, "ui/maya_standby.py sync")
        sb.count_mayas(self.on())
        if self.on():
            self._show.start()
        else:
            self._show.stop()
        self.refresh()

    def _switched(self):
        """替えた条件で用意し直す。画面の状態（前面・最小化・しまっている）には頼らない。

        そのまま start を呼ぶと、部品は落ち着くまで 3 秒待ち、その間は前の版を «準備完了» と答える。
        先に止めてから始めると、すぐ前の物を閉じて用意に入る。"""
        spec, self._next = self._next, None
        try:
            if spec is None or not self.on() or sb.STARTED == spec["key"] or sb.SETTLE is not None:
                return                        # SETTLE の間は、落ち着いた時に refresh が今の条件で始める
            sb.ask(sb.host().stop)
            sb.ask(lambda h=sb.host(): h.start(spec))
            sb.STARTED = spec["key"]
        except Exception as _e:
            _swallow(_e, "ui/maya_standby.py _switched")
        self.refresh()

    def _renew(self, spec) -> bool:
        """MFM の入れた古い連携を新しくする。人の手が入っていない物だけなので、聞かずに行う。"""
        try:
            sb.update_bridge(spec["version"])
        except OSError as _e:                 # 書けない。裏は使わず、起動と «開く» は普通の起動で動く
            _swallow(_e, "ui/maya_standby.py _renew")
            self.problem = "locked"
            return False
        self.problem = sb.bridge_problem(spec["version"], spec["key"]["env"])
        return not self.problem

    def set_enabled(self, on: bool):
        """オン/オフの切り替え。連携がまだ無い時だけ、入れてよいかを聞く。"""
        w = self._win
        if on and w._maya_inst:
            ver = str(w._maya_inst.version)
            prob = sb.bridge_problem(ver, w._maya_launch_env())
            if prob == "none":
                ok = QMessageBox.question(
                    w, tr("裏起動", "Standby Maya"),
                    tr("裏起動には、Maya との連携が必要です。\n\n"
                       "Maya の設定フォルダに、Manager 専用のファイルだけを入れます。\n"
                       "入れてオンにしますか？",
                       "Standby needs the Maya bridge.\n\n"
                       "Only the Manager's own files are added to the Maya settings folder.\n"
                       "Install it and turn standby on?"),
                    QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes
                try:
                    if ok:
                        sb.update_bridge(ver)
                except OSError as e:
                    ok = False
                    QMessageBox.warning(w, tr("裏起動", "Standby Maya"),
                                        tr("連携を入れられませんでした。\n%s", "Could not install the bridge.\n%s") % e)
                on = ok
            elif prob in ("appdir", "custom"):
                QMessageBox.information(w, tr("裏起動", "Standby Maya"), _reasons()[prob])
                on = False
        w._sm.set(sb.KEY, bool(on))
        self.sync(force=True)
        sync_all(w)
        return bool(on)

    def track(self, pids):
        """普通に起動した Maya も «使用中» に数える。"""
        h = sb.host(False)
        if h is None:
            return
        for pid in pids:
            if pid:
                sb.ask(lambda p=int(pid): h.track(p))

    # ── 起動 ────────────────────────────────────────────────
    def reserved(self):
        return [j["port"] for j in sb.JOBS]

    def _job_here(self):
        port = getattr(self._win._bridge, "port", None)
        return next((j for j in sb.JOBS if j["port"] == port), None)

    def busy_here(self) -> bool:
        """今の接続先が、別のファイルを開いている途中か。"""
        return self._job_here() is not None

    def join(self, code, label, log, opens, gate=None) -> bool:
        """起動の途中の Maya に関わる操作なら引き受ける。True = もう何もしなくてよい。"""
        say = self._win.statusBar().showMessage
        if opens and log and any(j["log"] == log for j in sb.JOBS):
            say(tr("すでに開いている途中です: %s", "Already opening: %s") % label, 6000)
            return True
        job = None if opens else self._job_here()
        if job is None:
            return False
        job["then"].append((code, label, gate))      # 開いたシーンへの続き（インポートなど）
        say(tr("開き終わったら実行します: %s", "Will run once the scene is open: %s") % label)
        return True

    def just_pressed(self) -> bool:
        """起動ボタンの 2 度押しか。準備済みの Maya はすぐ出るので、2 回目で次の 1 つまで出さない。"""
        return time.monotonic() - self._pressed < self.PRESS_GUARD_SEC

    def usable(self) -> bool:
        """今の «開く» は、待機中の Maya で開く事になるか。"""
        h = sb.host(False)
        if not self.on() or self.problem or h is None:
            return False
        return sb.state(h)["state"] in USABLE and not sb.stuck() and (
            self.busy_here() or not self._win._bridge.is_connected(timeout=0.3))

    def open(self, code="", label="", log=None, gate=None) -> bool:
        """待機中の Maya を呼び出す。使える物が無ければ False（普通に起動する）。

        押した操作（クリック・キー・確認のボタン）の処理の中で、その場で呼ぶ事。後回しにすると
        MFM が前面でなくなり、Windows が Maya を最前面へ出させない事がある。

        gate（シーンクリーンアップの点検の対象）がある時は、呼び出した Maya には使えるプラグインだけを
        聞き、いつもの点検と確認を済ませてから、つながった Maya へ «開く» を 1 回送る。"""
        w = self._win
        if not self.on() or self.problem or sb.host(False) is None:
            return False
        now = time.monotonic()
        try:
            spec, h = self._spec(), sb.host()
            was = sb.state(h)
            if spec is None or sb.stuck() or was["state"] not in USABLE:
                return False
            port, present = quick_free_port(reserved=self.reserved())
            out = sb.new_result_path() if code else ""
            r = h.open(spec["key"], port=port,
                       python=sb.request_code(AVAIL_CODE if gate else code, out) if code else None)
        except Exception as _e:
            _swallow(_e, "ui/maya_standby.py open")
            return False
        if r["result"] == "unavailable":
            return False
        if not code:
            self._pressed = now
        self._add(kind="standby", ticket=r["ticket"], pid=r["pid"], port=port, code=code, label=label,
                  log=log, gate=gate, out=out, limit=now + self._patience(r["result"], was))
        if r["pid"]:
            sb.MINE.add(int(r["pid"]))
        self._since = now
        w._launching.begin("maya")            # «開く» から来た時も、押した所で見た目を変える
        w._launching.follow("maya", r["pid"], standby=True)
        w._point_to_launched(port, r["pid"], present)
        ver = spec["version"]
        w.statusBar().showMessage(
            (tr("待機していた Maya %s を開きました", "Opened the standby Maya %s")
             if r["result"] == "handed" else
             tr("準備中の Maya %s を、続きから開きます", "Opening Maya %s from where its startup was")) % ver
            + ("  " + label if label else ""))
        self.refresh()
        return True

    @staticmethod
    def _patience(how, was) -> float:
        """押してから、窓が出ない裏の Maya をあきらめて普通の起動へ替えるまでの秒数。

        準備済みは 1 秒以内に出る（実機）ので 5 秒。準備の途中は、前回かかった時間から残りを見積もり、その 2 倍 + 10 秒
        （15〜60 秒）。普通の起動は始めからやり直しなので、残りの見込みより早く替えると、かえって遅くなる。"""
        if how == "handed":
            return 5.0
        if not was.get("last_prep"):
            return 60.0
        rest = max(0.0, was["last_prep"] - (was.get("elapsed") or 0.0))
        return min(60.0, max(15.0, 10.0 + 2 * rest))

    def launched(self, proc, port, wrapper, code, label, log, gate=None):
        """普通に起動した Maya。code があれば、この Maya につながった時に送る。"""
        pid = None if wrapper else getattr(proc, "pid", None)
        self.track([pid])
        if code:
            self._add(kind="launch", pid=pid, port=port, code=code, label=label, log=log, gate=gate)

    def _add(self, **job):
        job.update(t=time.monotonic(), again=job["log"], seen=0, then=[], arm=self._win.__dict__.get("_dcc_arm"))
        self._win._dcc_arm = None
        sb.JOBS.append(job)
        self._jobs.start()

    # ── 結果の見張り ──────────────────────────────────────────
    def _poll(self):
        if getattr(self._win, "_rebuilding", False):      # 続きは新しい窓が見る
            return
        for job in list(sb.JOBS):
            try:
                done = {"standby": self._step_standby, "launch": self._step_launch,
                        "sent": self._step_sent}[job["kind"]](job)
            except Exception as _e:
                _swallow(_e, "ui/maya_standby.py _poll")
                done = True
            if done and job in sb.JOBS:
                sb.JOBS.remove(job)
        if not sb.JOBS:
            self._jobs.stop()

    def _bridge_to(self, job, port):
        """この起動の Maya にだけ届く送信口。"""
        from core import dcc_target as dt
        from ui.main_window_dcc import _to_maya
        if job["pid"]:
            return _to_maya(port, dt.who_of(job["pid"]))
        job["who"] = job.get("who") or dt.owner(port)
        return _to_maya(port, job["who"])

    def _send(self, job, avail=None):
        """つながった Maya へ «開く» を 1 回送る。点検の対象なら、先に点検と確認をする。

        点検の間、この Maya は «ただ接続中の Maya» なので、結果待ちからは外しておく。"""
        w, port = self._win, self._port_of(job)

        def go():
            w._dcc_arm = job["arm"]
            h = sb.host(False)
            born = h.win.created(job["pid"]) if h is not None and job["pid"] else None
            sb.JOBS.append(dict(job, kind="sent", log=None, born=born, port=port))
            self._jobs.start()
            w._bridge_send_async(job["code"], job["label"], bridge=self._bridge_to(job, port))
        if job["gate"]:
            w._stale_gate(*job["gate"], go, port=port, avail=avail)
        else:
            go()
        return True

    def _step_standby(self, job):
        w, h = self._win, sb.host(False)
        got, t = sb.read(lambda: h.ticket(job["ticket"])) if h is not None else (True, None)
        if t is None:
            return got                         # 返事が無いだけなら、待ち続ける
        if t["pid"] and job["pid"] != t["pid"]:
            job["pid"] = t["pid"]
            claim = (getattr(w, "_launch_claims", None) or {}).get("maya")
            if claim and claim["port"] == job["port"]:
                claim["pid"] = int(t["pid"])
            w._launching.follow("maya", t["pid"], standby=True)
        if job["pid"] and not job.get("shown") and sb.shown_windows(job["pid"]):
            job["shown"] = True
            sb.MINE.discard(int(job["pid"]))
        if t["status"] == "pending":
            # 取り消せた時だけ替える。取り消せない（もう開き始めた）のに起動を重ねると、二重に開く
            if job.get("shown") or time.monotonic() < job["limit"] or not getattr(h, "cancel", None):
                return False
            if not sb.read(lambda: h.cancel(job["ticket"]))[1]:
                return False
            got, t = sb.read(lambda: h.ticket(job["ticket"]))
            if t is None:
                return got
        reply = sb.take_result(job["out"]) if job["out"] else None
        w._refresh_maya_connections()
        sb.MINE.discard(int(job["pid"] or 0))
        if t["status"] == "opened":
            if job["gate"]:
                return self._send(job, parse_avail(reply))
            if job["code"]:
                w._last_done_port = self._port_of(job)
                w._on_bridge_done(True, job["label"], reply)
            job.update(kind="sent", log=None, born=None)
            return not job["then"]
        if not t["began"] and job.get("shown") and not job["code"]:
            return True                        # 起動ボタンで出した窓を、準備の途中で閉じた。もう 1 つ立ち上げない
        if not t["began"]:
            w.statusBar().showMessage(
                tr("待機中の Maya を使えなかったため、普通に起動します", "Standby Maya was not usable; launching normally"))
            sb.JOBS.remove(job)
            w._dcc_arm = job["arm"]
            w._start_maya(job["code"], job["label"], job["log"], job["gate"], again=True)
            for x in sb.JOBS:
                if x["kind"] == "launch" and x["code"] and x["code"] == job["code"]:
                    x["then"] = job["then"]
            return True
        self._ask_again(job, t["error"])
        return True

    def _ask_again(self, job, error):
        from ui import main_window_dcc as mwd
        again = tr("もう一度開く", "Open again")
        text = (tr("開いている途中で Maya が終了しました: %s", "Maya closed while opening: %s")
                if error == "exited" else tr("開けませんでした: %s", "Could not open: %s")) % job["label"]

        def chosen(ans):
            if ans == again:
                self._win._dcc_arm = job["arm"]
                self._win._launch_maya(job["code"], job["label"], job["again"], job["gate"])
        mwd.ask_choice(self._win, text, "" if error == "exited" else error,
                       [again, tr("閉じる", "Close")], chosen)

    def _port_of(self, job):
        """この起動の Maya が実際に開いたポート（予約した番号に来るとは限らない）。"""
        for port, pid in (getattr(self._win, "_conn_pids", None) or {}).items():
            if job["pid"] and pid and int(pid) == int(job["pid"]):
                return int(port)
        return job["port"]

    def _step_launch(self, job):
        w = self._win
        if time.monotonic() - job["t"] > self.LAUNCH_WAIT_SEC:
            w.statusBar().showMessage(tr("起動待ちをやめました: %s", "Gave up waiting: %s") % job["label"], 8000)
            return True
        if time.monotonic() - job.get("tried", 0) < 1.5:
            return False
        job["tried"] = time.monotonic()
        port = self._port_of(job)
        other = (getattr(w, "_conn_pids", None) or {}).get(port)
        bridge = self._bridge_to(job, port)
        if (job["pid"] and other and int(other) != int(job["pid"])) or not bridge.is_connected(timeout=0.3):
            job["seen"] = 0
            return False
        job["seen"] += 1
        if job["seen"] < 2:                    # ポートが開いた直後は、まだ動かせないことがある
            return False
        return self._send(job)

    def _step_sent(self, job):
        """開き終わるのを待つ。途中で落ちたら知らせ、終わったら続きを 1 つずつ送る。"""
        from ui.main_window_dcc import _dcc_pending_for
        h, port = sb.host(False), self._port_of(job)
        if job["born"] is not None and h is not None and not h.win.alive(job["pid"], job["born"]):
            self._win._clear_dcc_pending(port=port)
            self._ask_again(job, "exited")
            return True
        if _dcc_pending_for(self._win, port) is not None:
            return False
        if job["then"]:
            job["born"] = None                 # «開く» は済んだ。この先で閉じられても聞かない
            code, label, gate = job["then"].pop(0)

            def go():
                self._win._bridge_send_async(code, label, bridge=self._bridge_to(job, port))
            if gate:
                self._win._stale_gate(*gate, go, port=port)
            else:
                go()
        return not job["then"]

    # ── 表示 ────────────────────────────────────────────────
    def refresh(self):
        chip, w = self._chip, self._win
        if chip is None:
            return
        chip.setVisible(True)
        c = getattr(w, "_compact_ctl", None)
        if not self.on():
            self.now = None
            chip.show_off(bool(w._maya_inst))
            if c is not None:
                c.show_standby(None)
            return
        h = sb.host(False)
        s = sb.state(h) if h is not None else {}
        if sb.SETTLE is not None:
            s = {"state": "paused", "reason": "boot"}
            if time.monotonic() - self._looked >= 5:
                self._looked = time.monotonic()
                if sb.SETTLE.done():
                    sb.SETTLE = None
                    QTimer.singleShot(0, self.sync)
        elif self.problem == "first" and time.monotonic() - self._looked >= 5:
            self._looked = time.monotonic()    # 一度使って閉じたら、何も押さなくても用意を始める
            if w._maya_inst and sb.has_prefs(w._maya_inst.version):
                QTimer.singleShot(0, self.sync)
        used = sb.look(s)                      # 窓が見えていなくても数える（接続先から裏の Maya を外すため）
        if self._next is not None:             # 前の版の «準備完了» を、替えた先の物として見せない
            s = {"state": "waiting", "version": self._next["version"], "last_prep": s.get("last_prep")}
        if s.get("state") == "ready":
            self._since = time.monotonic()
        long = self._prep.feed({} if self.problem else s)
        self.now = now = _told(s, self.problem, time.monotonic() - self._since, used, long)
        if w.isVisible() and not w.isMinimized() and not w._parked_in_compact():
            chip.show_now(now)
        if c is not None:
            c.show_standby(now)
        for fn in self.watchers:
            fn(now)

    def _pressed_chip(self):
        """オフなら、その場でオンにする。オンなら、オフにできるメニューを出す。"""
        if self.on():
            self._menu()
        else:
            self.set_enabled(True)

    def _menu(self):
        from core.compat import QMenu
        m = QMenu(self._chip)
        a = m.addAction(tr("裏起動", "Standby"))
        a.setCheckable(True)
        a.setChecked(self.on())
        a.triggered.connect(lambda on=False: self.set_enabled(on))
        m.setAttribute(Qt.WA_DeleteOnClose, True)
        m.popup(self._chip.mapToGlobal(self._chip.rect().bottomLeft()))


# ── 印 ──────────────────────────────────────────────────────
#: 呼び出せる状態。blocked = 窓が人の返事を待っている（呼び出すと、その窓ごと前に出る）
USABLE = ("ready", "preparing", "blocked")
#: 見せる状態 → (形, 色の役割)。cannot = この起動設定・連携では裏起動できない（薄い印だけ。理由は説明に書く）
_LOOK = {"ready": ("check", "status_ok"), "preparing": ("ring", "status_busy"), "cannot": ("pause", "status_muted"),
         "off": ("power", "on_surface_variant"), "off_dim": ("power", "status_muted")}


def _view(s, problem="") -> str:
    """部品の状態 → 見せる状態。失敗・やり直し・窓の返事待ちは、どれも «準備中»（裏で続いている）。"""
    if problem or s.get("reason") == "no_agent":
        return "cannot"
    return "ready" if s.get("state") == "ready" else "preparing"


def _reasons():
    return {"low_memory": tr("メモリの空きが少ないため、空くのを待っています", "Waiting for free memory"),
            "boot": tr("Windows の起動が落ち着くのを待っています", "Waiting for Windows to finish starting up"),
            "hold": tr("ビルドや導入が終わるのを待っています", "Waiting for a build or install to finish"),
            "other": tr("別の Maya File Manager が受け持っています", "Another Maya File Manager is handling it"),
            "backoff": tr("うまく用意できなかったため、もう一度用意します", "The last try failed; preparing another"),
            "failed": tr("うまく用意できなかったため、もう一度用意します", "The last try failed; preparing another"),
            "changed": tr("ツールや設定が変わったため、新しく用意します", "Tools or settings changed; preparing a new one"),
            "none": tr("Maya との連携が入っていないため、使えません", "Not available: the Maya bridge is not installed"),
            "custom": tr("Maya との連携のファイルが書き換えられているため、裏起動は使えません",
                         "Standby is not available: the Maya bridge file was edited"),
            "locked": tr("Maya との連携を新しくできないため、使えません", "Not available: the Maya bridge could not be updated"),
            "first": tr("この版の Maya をまだ使っていないため、待っています。一度起動して閉じると、自動で用意します",
                        "This Maya version has not been used yet. Launch it once and close it; "
                        "standby then starts by itself"),
            "no_agent": tr("Maya との連携が動いていないため、使えません", "Not available: the Maya bridge did not respond"),
            "appdir": tr("この起動設定は別の設定フォルダ（MAYA_APP_DIR）を使うため、裏起動は使えません",
                         "Standby is not available: this launch profile uses another settings folder (MAYA_APP_DIR)")}


def _steps():
    return {"starting": tr("Maya を起動しています", "Starting Maya"),
            "loading": tr("プラグインとツールを読み込んでいます", "Loading plug-ins and tools"),
            "window": tr("Maya の窓ができるのを待っています", "Waiting for the Maya window"),
            "settling": tr("読み込みが落ち着くのを待っています", "Waiting for loading to settle"),
            "slow": tr("いつもより時間がかかっています", "Taking longer than usual")}


def _time(sec):
    m, s = divmod(int(sec), 60)
    return tr("%d分%02d秒", "%dm %02ds") % (m, s) if m else tr("%d秒", "%ds") % s


def _gb(mb):
    return "%.1f GB" % (mb / 1024.0)


class StandbyChip(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mfmStandbyChip")
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setAutoRaise(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(dpx(12), dpx(12)))
        self.setFixedHeight(dpx(25))              # 隣の欄と同じ高さ
        self.setStyleSheet(dcss(
            "QToolButton#mfmStandbyChip{color:%(on_surface_variant)s;font-size:%(caption_px)spx;"
            "padding:0px 2px;margin:0px;min-width:0px;border:none;background:transparent;}"
            "QToolButton#mfmStandbyChip:hover{color:%(on_surface)s;}"
            "QToolButton#mfmStandbyChip[off=\"true\"]{border:1px solid %(outline)s;border-radius:6px;}"
            "QToolButton#mfmStandbyChip[off=\"true\"]:hover{background:%(state_hover)s;}" % qss_vars()))
        self._key, self._texts, self._at = None, [""], None
        self.setVisible(False)

    def place(self, right, top, height, room):
        """右端の位置と、使える幅を受け取る（帯の _HeaderRow が呼ぶ）。"""
        self._at = (right, top + (height - self.height()) // 2, room)
        self._fit()

    def _fit(self):
        """入る中で一番くわしい文にする。省く順は、状態の文 → CPU → メモリ。印は必ず残す。"""
        fm = self.fontMetrics()
        for t in self._texts:
            # 印だけの時は、上の «起動設定» の印と同じ幅（列がそろう）。4 は印と文字の間（スタイルが空ける分）
            w = dpx(12) + 4 + fm.horizontalAdvance(t) + dpx(4) if t else dpx(30)
            if self._at is None or w <= self._at[2]:
                break
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if t else Qt.ToolButtonIconOnly)
        self.setText(t)
        if self._at is not None:
            self.setGeometry(self._at[0] - w, self._at[1], w, self.height())

    def show_state(self, s, problem="", waited=0.0, used=0):
        self.show_now(_told(s, problem, waited, used))

    def show_off(self, able=True):
        """オフの時の顔: 1 回押すとオンになるボタン。Maya が無い時は薄くし、理由を説明に出す。"""
        self._face(able, True)
        self._texts = [""]
        self._fit()
        self._mark("off" if able else "off_dim")
        self.setToolTip(tr("裏起動をオンにする\n使用中の Maya とは別に、起動済みの Maya を 1 つ裏で待たせます。\n"
                           "起動と «開く» で、すぐ前に出ます。",
                           "Turn standby on\nKeeps one started Maya waiting in the background, apart from the ones in use.\n"
                           "Launch and open bring it up right away.") if able else
                        tr("裏起動\nMaya が見つからないため、使えません", "Standby\nNot available: no Maya was found"))

    def _face(self, able, off):
        self.setEnabled(able)
        if self.property("off") != off:
            self.setProperty("off", off)
            self.style().unpolish(self)
            self.style().polish(self)
        self.setAccessibleName(tr("裏起動をオンにする", "Turn standby on") if off else tr("裏起動", "Standby"))

    def _mark(self, key):
        if self._key != key:
            self._key = key
            self.setIcon(mark_icon(key))

    def show_now(self, now):
        self._face(True, False)
        self._texts = now["texts"]
        self._fit()
        self._mark(now["view"])
        self.setToolTip("\n".join(now["tip"]))


def mark_icon(view):
    return _shape_icon(*_LOOK[view])


def _told(s, problem="", waited=0.0, used=0, long=None) -> dict:
    """今の見せ方。帯の印・コンパクト・通知領域で同じ物を使う。

    texts はくわしい順。幅が足りない時は後ろの短い方を使い、省いた分は説明（tip）で読む。"""
    st, load = _view(s, problem), s.get("load")
    texts = [""]
    if st == "ready" and load:
        mem = _gb(load["ws_mb"])
        texts = [tr("%s・%d%%", "%s · %d%%") % (mem, round(load["cpu_percent"])), mem, ""]
    elif st == "preparing":
        texts = [tr("準備中 %s", "Preparing %s") % _time(waited), _time(waited), ""]
    return {"view": st, "texts": texts, "tip": _tip(s, problem, st, waited, used, long)}


def _tip(s, problem, st, waited, used, long=None):
    """説明。1 行目に状態、次に待っている物、数、負荷。"""
    name = tr("裏起動", "Standby") + (" — Maya %s" % s["version"] if s.get("version") else "")
    load, why = s.get("load"), problem or s.get("reason") or ""
    if st == "cannot":
        return [name, _reasons().get(why, "")]
    out = [name + ": " + (tr("準備完了", "Ready") if st == "ready"
                          else tr("準備中 %s", "Preparing %s") % _time(waited))]
    if st == "preparing":
        if s.get("blocked"):
            out.append(tr("Maya の窓が返事を待っています: %s", "A Maya window is waiting for an answer: %s")
                       % " / ".join(str(t)[:60] for t in list(s["blocked"])[:3]))
            out.append(tr("起動か «開く» を押すと、その窓が出ます", "Press Launch or open a scene to show it"))
        elif long:
            out += _long(long)
        else:
            out.append(_reasons().get(why) or _steps().get(s.get("step") or "starting") or _steps()["starting"])
        if s.get("retry_in"):
            out.append(tr("%s後に、もう一度用意します", "Next try in %s") % _time(s["retry_in"]))
        if s.get("last_prep"):
            out.append(tr("前回は %s", "Last time: %s") % _time(s["last_prep"]))
    c = s.get("counts") or {}
    out.append(tr("裏の Maya %d 本・使用中の Maya %d 本", "Standby Maya: %d, Maya in use: %d")
               % (int(bool(c.get("ready") or c.get("preparing"))), used))
    if load:
        out.append(tr("裏の Maya のメモリ %s（確保 %s）・CPU %.1f%%",
                      "Standby Maya memory %s (committed %s), CPU %.1f%%")
                   % (_gb(load["ws_mb"]), _gb(load["private_mb"]), load["cpu_percent"]))
    return out


def _long(d):
    """普段より長い時に足す行。測った事だけを書き、原因は推測しない（core/standby.py の Prep）。"""
    out = [_steps()["slow"],
           tr("%s（%s）", "%s (%s)") % (_steps().get(d["step"]) or _steps()["starting"], _time(d["sec"]))]
    if d["pc"] is not None:
        out.append(tr("PC が混んでいます（CPU %d%%）", "This PC is busy (CPU %d%%)") % round(d["pc"]))
    if d["idle"]:
        out.append(tr("裏の Maya は今、CPU をほとんど使っていません", "The standby Maya is hardly using the CPU right now"))
    return out


def _shape_icon(shape, role):
    """色だけに頼らない印。済み = ✓ 入りの丸、準備中 = 欠けた輪、使えない = 縦 2 本、オフ = 電源の印。"""
    n = dpx(12)
    v = qss_vars()
    pm = QPixmap(n * 2, n * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(n * 2 / 12.0, n * 2 / 12.0)
        col, bg = QColor(v[role]), QColor(v["surface"])
        cap = QPen(bg, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        if shape == "ring":
            p.setPen(QPen(col, 2.0, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QtCore.QRectF(1.8, 1.8, 8.4, 8.4), 90 * 16, -250 * 16)
        elif shape == "power":
            p.setPen(QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QtCore.QRectF(1.6, 2.2, 8.8, 8.8), 125 * 16, 290 * 16)
            p.drawLine(QtCore.QPointF(6, 1.0), QtCore.QPointF(6, 5.6))
        elif shape == "pause":
            p.setPen(QPen(col, 2.2, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QtCore.QPointF(4, 2.6), QtCore.QPointF(4, 9.4))
            p.drawLine(QtCore.QPointF(8, 2.6), QtCore.QPointF(8, 9.4))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QtCore.QRectF(0.6, 0.6, 10.8, 10.8))
            p.setPen(cap)
            p.drawLine(QtCore.QPointF(3.5, 6.2), QtCore.QPointF(5.3, 8.0))
            p.drawLine(QtCore.QPointF(5.3, 8.0), QtCore.QPointF(8.6, 4.2))
    finally:
        p.end()
    return QIcon(pm)
