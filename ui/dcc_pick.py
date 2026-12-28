# -*- coding: utf-8 -*-
"""送り先の Maya・Blender を決める（2026-12-26）。

送ってよいのは、自分で選んだ相手・Manager から起動した相手・落とした窓の相手だけ。どれでもない時は
動いている物の版とシーン名を見せて 1 回聞く。前の接続先が閉じても、別の相手へは切り替えない。
app は "maya" / "blender"。
MainWindowDccMixin の一部（self は MainWindow）。"""
from core import dcc_target as dt
from core.compat import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, Qt, QVBoxLayout
from core.diag import swallow as _swallow
from core.i18n import tr
from core.line_icons import face
from core.maya_bridge import IDENTIFY_CODE, parse_identify
from core.ui_scale import dpx, fit_minimum
from ui.dialog_util import apply_window_buttons


class TargetDialog(QDialog):
    """どの Maya・Blender へ送るかを聞く窓。Manager は止めない。常に手前（相手の後ろに隠れないように）。"""

    def __init__(self, what, found, on_send, on_launch, on_cancel, parent=None, name="Maya"):
        super().__init__(parent)
        self.setObjectName("mfmTargetAsk")
        self.setWindowTitle(tr("送り先の %s", "Send to which %s") % name)
        apply_window_buttons(self)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._found, self._done = found, False
        self._on_send, self._on_launch, self._on_cancel = on_send, on_launch, on_cancel
        lay = QVBoxLayout(self)
        lay.setContentsMargins(dpx(16), dpx(14), dpx(16), dpx(14))
        lay.setSpacing(dpx(10))
        self.what = QLabel(what)
        self.what.setWordWrap(True)
        lay.addWidget(self.what)
        self.pick = QComboBox()
        self.pick.setToolTip(tr("一度選ぶと、その %s が閉じるまで聞きません",
                                "Once chosen, you are not asked again until that %s closes") % name)
        for f in found:
            self.pick.addItem(f["label"], f["port"])
        lay.addWidget(self.pick)
        row = QHBoxLayout()
        row.addStretch(1)
        self.send_btn, self.launch_btn, self.cancel_btn = QPushButton(), QPushButton(), QPushButton()
        face(self.send_btn, tr("この %s へ送る", "Send to this %s") % name, primary=True)
        face(self.launch_btn, tr("新しく起動", "Launch new"))
        face(self.cancel_btn, tr("やめる", "Cancel"))
        for b, fn in ((self.send_btn, self._send), (self.launch_btn, self._launch), (self.cancel_btn, self.reject)):
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(b)
        lay.addLayout(row)
        self.finished.connect(self._ended)
        fit_minimum(self, 380)

    def _finish(self, fn, *args):
        if self._done:
            return
        self._done = True
        self.accept()
        fn(*args)

    def _send(self):
        self._finish(self._on_send, self._found[max(0, self.pick.currentIndex())])

    def _launch(self):
        self._finish(self._on_launch)

    def _ended(self, _result=0):
        """選ばずに閉じた（やめる・✕・Esc）。"""
        if not self._done:
            self._done = True
            self._on_cancel()


class MayaTargetMixin:

    def _target_bridge(self, app):
        return self._bl_bridge if app == "blender" else self._bridge

    def _rescan(self, app):
        self._refresh_blender_connections() if app == "blender" else self._refresh_maya_connections()

    def _choose_dcc(self, port, who, app="maya"):
        """この相手を接続先にする（選んだ・落とした・聞かれて答えた）。"""
        self._target_bridge(app).set_port(int(port), who)
        dt.CHOSEN.add(who)
        dt.save(self._sm, port, who, app)
        combo = getattr(self, "_bl_conn_combo" if app == "blender" else "_conn_combo", None)
        if combo is not None:
            combo.blockSignals(True)
            i = combo.findData(int(port))
            if i >= 0:
                combo.setCurrentIndex(i)
                if combo.itemData(0) is None:
                    combo.removeItem(0)             # «（… を選択）»
            combo.blockSignals(False)
        # 選んだ Maya にだけ、保存の見張りと、使えるプラグイン・ツールの調べを入れる
        self._rescan(app)

    def _drop_target(self, pid, app="maya"):
        """窓へ落とした時、その相手を接続先にする。分からなければ未選択にして、送る時に聞く。"""
        bridge = self._target_bridge(app)
        who = dt.who_of(pid) if pid else None
        ports = dt.ports_of(pid, app) if who else []
        if not ports:
            bridge.set_port(bridge.port)
        elif bridge.who != who:
            if self._launch_claim(app) not in (None, ports[0]):
                self._clear_launch_claim(app)
            self._choose_dcc(ports[0], who, app)

    def _find_running(self, app):
        """動いている相手の版とシーン名を聞く（別スレッド）。読むだけの問い合わせで、中身は変えない。"""
        from core import blender_bridge as bl
        from ui import main_window_dcc as mwd
        found = []
        for port, who in sorted(dt.running(app).items()):
            label = None
            try:
                ok, reply = mwd._to_dcc(app, port, who).send_python(
                    bl.IDENTIFY_CODE if app == "blender" else IDENTIFY_CODE, timeout=1.0)
                got = parse_identify(reply) if ok else None
                if got:
                    label = mwd._dcc_name(self._dcc_label(app), got[0], got[1], port)
            except Exception as _e:
                _swallow(_e, "ui/dcc_pick.py _find_running")
            if label is None:
                known = self._known_conns[app].get(port)
                if known and known[1] == who[0]:
                    label = known[0] + " …"
            if label:
                found.append({"port": port, "who": who, "label": label})
        return found

    def _ask_target(self, op) -> bool:
        """選んだ相手が無い時、送る前に聞く。聞くまでもない（1 本も動いていない）時は False。"""
        app = op["app"]
        asks = self.__dict__.setdefault("_target_ask", {})     # Maya と Blender は別々に聞く
        ask = asks.get(app)
        if ask is not None:                                    # 聞いている間に来た操作は、同じ答えで送る
            if not any(o["log"] and o["log"] == op["log"] for o in ask["ops"]):
                if op["opens"]:
                    ask["ops"] = [o for o in ask["ops"] if not o["opens"]]
                ask["ops"].append(op)
            if ask["dlg"] is not None:
                ask["dlg"].what.setText(self._ask_text(ask["ops"]))
                ask["dlg"].raise_()
            return True
        if not dt.running(app):
            return False
        ask = asks[app] = {"ops": [op], "dlg": None}
        self.statusBar().showMessage(tr("送り先の %s を確かめています…", "Checking which %s is open…")
                                     % self._dcc_label(app))
        self._run_bg(lambda: self._find_running(app), lambda found: self._show_target_ask(ask, found))
        return True

    @staticmethod
    def _ask_text(ops):
        first = ops[0]["label"]
        return first if len(ops) == 1 else tr("%s ほか %d 件", "%s and %d more") % (first, len(ops) - 1)

    def _show_target_ask(self, ask, found):
        app = ask["ops"][0]["app"]

        def launch():
            self._target_ask.pop(app, None)
            first, rest = ask["ops"][0], ask["ops"][1:]
            self._launch_with(first, rest)

        def cancel():
            self._target_ask.pop(app, None)
            self.statusBar().showMessage(tr("やめました: %s", "Cancelled: %s") % self._ask_text(ask["ops"]))

        def send(f):
            self._target_ask.pop(app, None)
            if dt.owner(f["port"]) != f["who"]:
                self.statusBar().showMessage(tr("その %s は閉じています", "That %s is closed") % self._dcc_label(app))
                self._rescan(app)
                return
            if self._launch_claim(app) not in (None, f["port"]):
                self._clear_launch_claim(app)
            self._choose_dcc(f["port"], f["who"], app)
            for op in ask["ops"]:
                self._send_chosen(op, f)

        if not isinstance(found, list) or not found:
            self._target_ask.pop(app, None)
            for op in ask["ops"]:
                self._offer_launch(op)
            return
        ask["dlg"] = TargetDialog(self._ask_text(ask["ops"]), found, send, launch, cancel,
                                  parent=self.window(), name=self._dcc_label(app))
        ask["dlg"].show()
        ask["dlg"].raise_()

    def _send_chosen(self, op, f):
        from ui import main_window_dcc as mwd

        def go():
            if op["arm"] and mwd._dcc_pending_for(self, f["port"]) is not None:
                self.statusBar().showMessage(tr("前の操作が終わっていないため送りませんでした: %s",
                                                "Not sent; the previous action has not finished: %s") % op["label"], 10000)
                return
            self._dcc_arm = op["arm"]
            self._bridge_send_async(op["code"], op["label"], timeout=8.0 if op["app"] == "blender" else 6.0,
                                    bridge=mwd._to_dcc(op["app"], f["port"], f["who"]))
        if op["gate"]:
            self._stale_gate(*op["gate"], go, port=f["port"])
        else:
            go()
