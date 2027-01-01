"""
MainWindow の DCC 連携部（Mixin）
===========
The central QMainWindow that hosts all panels as dockable widgets.

Layout (default)
----------------
  ┌─────────────────────────────────────────────────────┐
  │  MenuBar                                            │
  │  ToolBar (quick-nav buttons, Maya ver, action mode) │
  ├──────────────┬──────────────────────────┬───────────┤
  │  Bookmark    │                          │ History   │
  │  Panel       │  Browser Panel           │ Panel     │
  │  (dock-left) │  (central)               │(dock-right│
  │              │                          │           │
  │              │                          │           │
  ├──────────────┴──────────────────────────┴───────────┤
  │  StatusBar (path | Maya version | message)          │
  └─────────────────────────────────────────────────────┘
"""
from core.diag import swallow as _swallow  # r112
from core.compat import is_alive as _is_alive

import os
from pathlib import Path

from core.compat import (
    Qt, QHBoxLayout, QVBoxLayout, QLabel, QMessageBox, QInputDialog, QDialog,
    QApplication, QPushButton, QTextEdit, QTimer, QObject, Signal,
)
from core.maya_version import (
    MayaInstallation, find_installed_maya_versions, launch_maya,
)
from core.maya_bridge import (MayaBridge, escape_path, scan_open_ports,
                              scan_ports, find_free_port, free_port_and_present,
                              IDENTIFY_CODE,
                              parse_identify)
from core.blender_version import (BlenderInstallation, find_installed_blender_versions,
                                  launch_blender)
from core import blender_bridge as _bl
from core import dcc_target as _dt
from core import standby as _sb
from core.file_operations import dcc_for_path
from core.i18n import tr
from core.line_icons import face
from core.own_theme import qss_vars
from core.ui_scale import fit_minimum
def _tv():
    """テーマトークン（色・形状・書体）。**遅延 import** すること。
    トップレベルで core.theme_engine から名前を取り込むと、Maya 内の
    ホットリロードや部分再読込で «partially initialized module» に当たり
    ImportError（cannot import name 'qss_vars'）になる（r82 で実害）。"""
    return qss_vars()
from ui.dialog_util import pick_open_file  # r145
from ui.dcc_pick import MayaTargetMixin


# ---------------------------------------------------------------------------
# History Panel (inline – keeps it self-contained)
# ---------------------------------------------------------------------------





# «シーンを開く» のように後戻りできない操作は、読み込み中に次を送ると
# Maya ごと固まる（commandPort は受け取ったデータを «後で» 処理するため）。
# → この種別は «前の送信が片付くまで» 受け付けない（r119e）。
# これは «重複を捨てる» ガードではなく «まだ走っている» という状態の話なので、
# r145 の時間窓撤去の対象外。
# クラス属性ではなくモジュール定数にしてあるのは、Mixin を «部分的に»
# 真似た呼び出し元（テストの軽量スタブ等）でも必ず効かせるため。
DESTRUCTIVE_KINDS = ("open", "run_script")
# 応答が来ないまま固まった時の最後の砦。シーンの読み込みは数分かかる
# ことがあるので長めに取る（短いと «まだ開いている最中» に次を送れてしまう）。
DESTRUCTIVE_HOLD_SEC = 600.0


def _force_hide(w):
    """閉じたはずの窓が見えたままなら隠して片付ける（2026-12-17）。"""
    try:
        if w is not None:
            try:
                w._running = False
                w._no_restore = True
            except Exception:
                pass
            w.hide()
            w.deleteLater()
    except Exception:
        pass


def _stale_or_go(host, path, kind, go):
    """r158: 点検の仕組み（_stale_gate）を持つ窓なら点検してから、持たない呼び出し元
    （テストの代役等）ならそのまま go()。"""
    gate = getattr(host, "_stale_gate", None)
    if gate is None or getattr(host, "_sm", None) is None or not hasattr(host, "_run_bg"):
        return go()
    if getattr(host, "_standby", None) is not None and host._sm.get(host.STALE_CHECK_KEY, False) \
            and not host._maya_answers():
        return go()          # 相手の Maya がまだいない。起動して開く直前に点検する（_later_gate）

    def passed():
        host._gate_passed = True
        try:
            return go()
        finally:
            host._gate_passed = False
    return gate(path, kind, passed)


def _emit_if_alive(notifier, name, *args):
    """ワーカーからの通知。待っている間に窓が作り直されて（言語・テーマの切替）
    通知先が消えていたら、黙って捨てる（新しい窓が自分で調べ直す）。"""
    try:
        getattr(notifier, name).emit(*args)
    except RuntimeError:
        pass


def _to_maya(port, who):
    """その番号の、その Maya（who）にだけ届く送信口。"""
    b = MayaBridge(port)
    b.strict, b.who = True, who
    return b


def _to_dcc(app, port, who):
    """_to_maya の Maya / Blender 両用。"""
    if app != "blender":
        return _to_maya(port, who)
    b = _bl.BlenderBridge(port)
    b.strict, b.who = True, who
    return b


def _dcc_name(app, ver, scene, port):
    return f"{app} {ver[:20]} — {os.path.basename(scene)[:40] or tr('無題', 'untitled')} (:{port})"


class MainWindowDccMixin(MayaTargetMixin):
    """MainWindow の **DCC 連携・ブリッジ・フリーズ監視** 部分（r114）。

    MainWindow から «メソッドをそのまま» 移しただけで、処理は変えていない。
    self._xxx は MainWindow.__init__ が用意する前提（Mixin なので同じ
    インスタンスに属する）。MainWindow 以外から継承しないこと。
    """

    def _dcc_label(self, dcc=None) -> str:
        return "Blender" if (dcc or self._dcc) == "blender" else "Maya"

    def _populate_version_combos(self):
        """Maya / Blender のバージョンコンボをそれぞれ埋める（r67: 両方常時表示）。"""
        mc, bc = self._maya_combo, self._blender_combo
        mc.blockSignals(True)
        mc.clear()
        # r119: 起動プロファイルがあればそれを並べる（同じバージョンの
        # 引数違いを «別の行» として選べるようにするため。ユーザー指示）。
        # 無ければ従来どおり «検出されたバージョンそのまま»。
        self._maya_profiles = []
        try:
            profiles = self._sm.get_maya_launch_profiles()
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _populate_version_combos")
            profiles = []
        by_ver = {str(i.version): i for i in self._maya_installs}
        if profiles:
            for prof in profiles:
                inst = by_ver.get(str(prof.get("version")))
                label = prof.get("label") or (
                    "Maya %s" % prof.get("version"))
                if inst is None:
                    label += tr("（未検出）", " (not found)")
                mc.addItem(label, inst)
                tip = tr("Maya %s", "Maya %s") % prof.get("version")
                if prof.get("args"):
                    tip += "\n" + prof["args"]
                if prof.get("env"):
                    tip += "\n" + tr("環境変数: %s", "Env: %s") % \
                        " ".join(prof["env"].split())
                if prof.get("wrapper"):
                    tip += "\n" + tr("ラッパー: %s", "Wrapper: %s") % prof["wrapper"]
                mc.setItemData(mc.count() - 1, tip, Qt.ToolTipRole)
                self._maya_profiles.append(prof)
            # r146: «PC に入っているものが正»。プロファイルを作っていない版も
            # 一覧に出す（後から入れた Maya がプロファイルが無いせいで
            # 出てこない、を起こさない）。
            covered = {str(prof.get("version")) for prof in profiles}
            for inst in reversed(self._maya_installs):
                if str(inst.version) not in covered:
                    mc.addItem(f"Maya {inst.version}", inst)
                    self._maya_profiles.append(None)
        else:
            for inst in reversed(self._maya_installs):
                mc.addItem(f"Maya {inst.version}", inst)
                self._maya_profiles.append(None)
        if not mc.count():
            mc.addItem(tr("Maya（未検出）", "Maya (not found)"), None)
            self._maya_profiles.append(None)
        sel = -1
        if self._maya_inst:
            # r146: 再走査でオブジェクトが作り直されても、選んでいた版
            # （実行ファイル）を選び直す。同一性（is）だけで見ていると、
            # 一覧を更新するたびに先頭へ戻ってしまう。
            want = self._install_key(self._maya_inst)
            for i in range(mc.count()):
                d = mc.itemData(i)
                if d is self._maya_inst or (d is not None and self._install_key(d) == want):
                    sel = i
                    break
        if sel >= 0:
            mc.setCurrentIndex(sel)
            d = mc.itemData(sel)
            if isinstance(d, MayaInstallation):
                self._maya_inst = d
        elif not getattr(self, "_inside_maya", False):
            # 選んでいた版がアンインストールされた（または未選択）→ 残っている版へ。
            # Maya の中で動いている時は一覧が空で、_maya_inst は «今の Maya»
            # なので触らない。
            # 開いた直後は、前回選んでいた版に戻す（裏起動もその版を待たせる）。
            last = str(self._sm.get("last_maya_version", "") or "")
            for i in range(mc.count()):
                d = mc.itemData(i)
                if last and isinstance(d, MayaInstallation) and str(d.version) == last:
                    mc.setCurrentIndex(i)
                    break
            d = mc.currentData()
            self._maya_inst = d if isinstance(d, MayaInstallation) else None
        mc.blockSignals(False)
        if getattr(self, "_standby", None) is not None:
            self._standby.sync()

        bc.blockSignals(True)
        keep_bl = self._install_key(getattr(self, "_blender_inst", None))
        bc.clear()
        for inst in reversed(self._blender_installs):
            # r80: Store 版と通常インストール版が同じ版で同居した時に区別できるよう
            # WindowsApps 配下は「(Store)」を添える（ツールチップに exe パス）
            store = "windowsapps" in str(inst.executable).lower()
            bc.addItem(f"Blender {inst.version}" + (" (Store)" if store else ""), inst)
            bc.setItemData(bc.count() - 1, str(inst.executable), Qt.ToolTipRole)
        if not self._blender_installs:
            bc.addItem(tr("Blender（未検出）", "Blender (not found)"), None)
        if keep_bl:
            for i in range(bc.count()):
                d = bc.itemData(i)
                if d is not None and self._install_key(d) == keep_bl:
                    bc.setCurrentIndex(i)
                    break
        d = bc.currentData()
        self._blender_inst = d if isinstance(d, BlenderInstallation) else None
        bc.blockSignals(False)

    # ── r146: PC のインストール状況に追従する ─────────────────────────
    # ユーザー報告 2026-10-26: 「新しく Maya 2022 を入れたがリストに出ない。
    # Blender も、インストールやアンインストールの後にリストと整合しない。
    # PC にインストールされているものを正として更新されるように。」
    # 従来は起動時に 1 回だけ調べていた。いまは
    #   * Manager がアクティブになった時（別のアプリでインストールして戻ってきた）
    #   * 一定間隔（INSTALL_RESCAN_MS）
    # に裏のスレッドで調べ直し、中身が変わった時だけ一覧を作り直す。
    INSTALL_RESCAN_MS = 60000
    INSTALL_RESCAN_MIN_GAP = 5.0          # アクティブ化の連打で走らせすぎない（秒）

    @staticmethod
    def _install_key(inst):
        """インストールを見分ける鍵（実行ファイルのパス）。None なら None。"""
        if inst is None:
            return None
        exe = getattr(inst, "executable", None)
        return (str(getattr(inst, "version", "")),
                os.path.normcase(str(exe)) if exe else "")

    def _start_install_watch(self):
        try:
            self._install_scan_running = False
            self._install_scan_last = 0.0
            self._install_timer = QTimer(self)
            self._install_timer.setInterval(self.INSTALL_RESCAN_MS)
            self._install_timer.timeout.connect(
                lambda: self._rescan_installs_async("timer"))
            self._install_timer.start()
            app = QApplication.instance()
            if app is not None and hasattr(app, "applicationStateChanged"):
                app.applicationStateChanged.connect(self._on_app_state_for_installs)
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _start_install_watch")

    def _on_app_state_for_installs(self, state):
        try:
            if state == Qt.ApplicationActive:
                self._rescan_installs_async("activated")
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _on_app_state_for_installs")

    def _rescan_installs_async(self, reason: str = ""):
        """裏のスレッドで Maya / Blender のインストールを調べ直す（UI は止めない）。"""
        import threading
        import time as _t
        if getattr(self, "_install_scan_running", False):
            return
        now = _t.monotonic()
        if reason == "activated" and \
                now - getattr(self, "_install_scan_last", 0.0) < self.INSTALL_RESCAN_MIN_GAP:
            return
        self._install_scan_running = True
        self._install_scan_last = now
        inside = bool(getattr(self, "_inside_maya", False))
        extra = [self._sm.get("blender_exe", "") or ""]

        def _run():
            maya, blender = None, None
            try:
                maya = [] if inside else find_installed_maya_versions()
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _rescan_installs_async(maya)")
            try:
                blender = find_installed_blender_versions(extra)
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _rescan_installs_async(blender)")
            self._install_scan_running = False
            try:
                self._bridge_notify.installs.emit(maya, blender, reason)
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _rescan_installs_async(emit)")

        threading.Thread(target=_run, daemon=True, name="mfm-install-scan").start()

    def _apply_rescanned_installs(self, maya, blender, reason: str = ""):
        """再走査の結果を一覧へ。中身が変わった時だけ作り直す（UI スレッド）。"""
        from core.maya_version import installs_signature
        changed = []
        try:
            if maya is not None and \
                    installs_signature(maya) != installs_signature(self._maya_installs):
                before = {str(i.version) for i in self._maya_installs}
                after = {str(i.version) for i in maya}
                self._maya_installs = list(maya)
                changed.append(("Maya", sorted(after - before), sorted(before - after)))
            if blender is not None and \
                    installs_signature(blender) != installs_signature(self._blender_installs):
                before = {str(i.version) for i in self._blender_installs}
                after = {str(i.version) for i in blender}
                self._blender_installs = list(blender)
                changed.append(("Blender", sorted(after - before), sorted(before - after)))
            if not changed:
                return
            self._populate_version_combos()
            try:
                m_exe = self._maya_inst.executable if self._maya_inst else None
                b_exe = self._blender_inst.executable if self._blender_inst else None
                self._dcc_hdr.set_app_icons(m_exe, b_exe)
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _apply_rescanned_installs(icons)")
            parts = []
            for app_name, added, removed in changed:
                if added:
                    parts.append(tr("%s %s を追加", "added %s %s") % (app_name, ", ".join(added)))
                if removed:
                    parts.append(tr("%s %s を削除", "removed %s %s") % (app_name, ", ".join(removed)))
            if parts:
                self.statusBar().showMessage(
                    tr("インストール状況を反映: %s", "Installed apps updated: %s") % " / ".join(parts),
                    8000)
            try:
                from core.maya_bridge import bridge_log
                bridge_log("installs rescan(%s): %r" % (reason, changed))
            except Exception:
                pass
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _apply_rescanned_installs")

    def _on_blender_version_changed(self, idx: int):
        inst = self._blender_combo.itemData(idx)
        self._blender_inst = inst if isinstance(inst, BlenderInstallation) else None

    def _on_dcc_switched(self, dcc: str):
        dcc = "blender" if dcc == "blender" else "maya"
        if dcc == self._dcc:
            return
        self._dcc = dcc
        self._sm.set("dcc_target", dcc, save=False)
        self.statusBar().showMessage(
            tr("操作対象を %s に切り替えました", "Target DCC: %s") % self._dcc_label())

    # r124: «起動» の二重実行を止める。Maya/Blender は起動に数十秒かかるため、
    # 反応が無いと見たユーザーがもう一度押し、2 本立ち上がる（実機で起こる）。
    # ポート割り当ても別になるので «どちらに繋がっているか分からない» 状態に
    # なり、たちが悪い。同じ DCC の起動は一定時間 1 回だけ通す。
    LAUNCH_COOLDOWN_SEC = 25.0

    def _launch_allowed(self, which: str) -> bool:
        import time as _t
        prev = (getattr(self, "_last_launch", None) or (None, 0.0))      # 窓が出たら消える（ui/launch_feedback.py）
        fb = getattr(self, "_launching", None)
        if (fb is not None and fb.busy(which)) or \
                (prev[0] == which and (_t.monotonic() - prev[1]) < self.LAUNCH_COOLDOWN_SEC):
            from ui.browser_panel import _mfm_log
            _mfm_log("launch: %s は起動処理中のため二重起動を抑止" % which)
            self.statusBar().showMessage(
                tr("%s は起動処理中です。立ち上がるまでお待ちください。",
                   "%s is still starting up. Please wait.") % which.capitalize(),
                6000)
            return False
        self._last_launch = (which, _t.monotonic())
        return True

    def _launch_dcc(self):
        if self._dcc == "blender":
            self._launch_blender()
        else:
            self._launch_maya()

    def _launch_blender(self):
        if not self._launch_allowed("blender"):
            return
        inst = self._blender_inst
        if not inst:
            QMessageBox.warning(self, "Blender",
                                tr("Blender が見つかりません。ポータブル版は環境変数 "
                                   "MFM_BLENDER_EXE に blender.exe のパスを設定してください。",
                                   "Blender not found. For a portable build, set "
                                   "MFM_BLENDER_EXE to blender.exe."))
            return
        fb = getattr(self, "_launching", None)
        if fb is not None:
            fb.begin("blender")
        try:
            # r152: 空きポートと «起動前からいた Blender» を同じ走査で取る
            port, present = _bl.free_port_and_present()
            proc = launch_blender(inst, command_port=port)
            # Store 版と blender-launcher は、起動した物とは別の Blender が開く
            exe = str(inst.executable).lower()
            pid = None if "windowsapps" in exe or "launcher" in exe else getattr(proc, "pid", None)
            if fb is not None:
                fb.follow("blender", pid, quiet=True)
            self._launched_is(port, _dt.who_of(pid), "blender")
            # r138: 起動中のこの Blender へ接続を向けておく（待たない）
            self._claim_launched_port("blender", port, pid=pid, present=present)
            self.statusBar().showMessage(
                tr("Blender %s を起動しました（連携ポート :%d）",
                   "Launched Blender %s (bridge port :%d)") % (inst.version, port))
            for delay in (6000, 15000, 30000):
                QTimer.singleShot(delay, self._refresh_connections)
        except Exception as e:
            if fb is not None:
                fb.end("blender")
            QMessageBox.critical(self, tr("起動エラー", "Launch Error"), str(e))

    # ------------------------------------------------------------------
    # 起動した DCC へ接続を向ける（r138）
    # ------------------------------------------------------------------
    # ユーザー指示 2026-10-08:
    #   「mayaとBlenderを起動した際には、最新で開いたものへコネクトを
    #     切り替えてください。この挙動の実装により、manager が拘束される
    #     ようであれば、不採用になります。」
    #
    # 拘束しないことが条件なので、**待たない**。起動時に «このポートに来るはず»
    # という予約だけを置き、実際の検出は従来どおりワーカースレッドの
    # スキャンに任せる。UI はその結果を受けるだけで、ソケット I/O も待ち合わせも
    # しない。タイマーは期限が来れば止まる。
    #
    # これがないと起きること（従来の不具合）:
    #   起動直後のスキャンでは新しい Maya のポートはまだ開いていない。
    #   _on_conn_list は «現在の接続先が一覧に無い» と見て、別の Maya へ
    #   勝手に乗り換えてしまう（bridge.set_port ごと）。

    LAUNCH_CLAIM_SEC = 180.0        # これを過ぎたら諦める（起動失敗等）
    LAUNCH_WATCH_MS = 4000          # 様子見の間隔（スキャン中なら即 return）

    def _claim_launched_port(self, dcc: str, port: int, pid=None, present=None):
        """«このポートに起動中の DCC が来る» と予約する（r138）。

        r146（ユーザー報告 2026-10-20「起動されたMayaを認識していないのか、
        起動時にコネクトが切り替わらなかった」「起動中のまま固まってる。
        mayaは動いてます」）: 予約したポートに来るとは限らない。実機の
        mfm_maya.log では、閉じかけの前の Maya が :20261 を掴んだまま
        応答しなくなり（connect が timed out）、新しい Maya は -command の
        commandPort :20261 に失敗して userSetup 側で :20262 を開いた。
        予約が :20261 のまま 180 秒動かず、一覧に出ている :20262 を採らない
        （«起動中… (:20261)» で固まる）。

        そこで予約には «起動した時点で一覧にいた顔ぶれ» と «起動した
        プロセスの PID» も持たせ、_on_conn_list で
          * PID が一致する Maya、または
          * 起動の後に **新しく現れた**（顔ぶれに無かった）識別済みの Maya
        が出てきたら、ポートが違ってもそれを «起動した当人» として採る。

        r152（ユーザー報告 2026-11-21「Manager から起動した最新の Maya に接続が
        切り替わっていないことが多々ある」。複数 Maya が前提）: 顔ぶれを
        «前回の一覧» だけで作っていたため、一覧の更新がまだ一度も終わって
        いない時（Manager を起動した直後など）や、前回は応答できなかった
        Maya がいる時は顔ぶれが欠ける。すると前から開いていた Maya を
        «新しく現れた» と取り違え、そこへ切り替えて予約を終えていた
        （実機 mfm_maya.log: 「予約 :20263 には来ず、新しく現れた :20262 を採る」が
        起動の約 1 秒後に出て、本物は数秒後に :20263 に来ている）。
        そこで present（起動した瞬間に使われていたポート。空きポートを
        探す走査で同時に取る）も顔ぶれに含める。前の起動の予約が残って
        いれば、その Maya も «起動した当人» の候補から外す（続けて 2 台
        起動した時に、1 台目を 2 台目と取り違えない）。"""
        import time as _t
        claims = getattr(self, "_launch_claims", None)
        if claims is None:
            claims = self._launch_claims = {}
        known = dict((getattr(self, "_last_conn_items", None) or {}).get(dcc, {}))
        ports = set(int(p) for p in (present or ()))
        ports |= set(int(p) for p in known)
        try:
            ports |= set(int(p) for p in (self._known_conns.get(dcc) or {}))
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _claim_launched_port(known_conns)")
        prev = claims.get(dcc) or {}
        others = set(prev.get("others") or ())
        if prev.get("pid"):
            others.add(int(prev["pid"]))
        if prev.get("port") is not None:
            ports.add(int(prev["port"]))
        claims[dcc] = {"port": int(port),
                       "until": _t.monotonic() + self.LAUNCH_CLAIM_SEC,
                       "pid": int(pid) if pid else None,
                       "known": known,          # {port: pid} 起動時点の顔ぶれ
                       "ports": ports,          # 起動時点で使われていたポート
                       "others": others}        # 先に起動した（まだ来ていない）PID
        t = getattr(self, "_launch_watch_timer", None)
        if t is None:
            t = QTimer(self)
            t.setInterval(self.LAUNCH_WATCH_MS)
            t.timeout.connect(self._watch_launch_claims)
            self._launch_watch_timer = t
        if not t.isActive():
            t.start()

    def _launch_claim(self, dcc: str):
        """生きている予約のポート。無ければ None（期限切れはここで捨てる）。"""
        import time as _t
        claims = getattr(self, "_launch_claims", None) or {}
        c = claims.get(dcc)
        if not c:
            return None
        if _t.monotonic() >= c["until"]:
            claims.pop(dcc, None)
            return None
        return c["port"]

    def _clear_launch_claim(self, dcc: str):
        claims = getattr(self, "_launch_claims", None) or {}
        claims.pop(dcc, None)
        if not claims:
            t = getattr(self, "_launch_watch_timer", None)
            if t is not None:
                t.stop()

    def _watch_launch_claims(self):
        """予約が残っている間だけ、接続一覧を見直す。

        _refresh_* はスキャン中なら即座に戻るので、ここで止まることは無い。"""
        alive = [d for d in ("maya", "blender") if self._launch_claim(d)]
        if not alive:
            t = getattr(self, "_launch_watch_timer", None)
            if t is not None:
                t.stop()
            return
        if "maya" in alive and not self._inside_maya:
            self._refresh_maya_connections()
        if "blender" in alive:
            self._refresh_blender_connections()

    def _refresh_connections(self):
        """Maya / Blender 両方の接続一覧を更新する（r67: 2つのコンボを常時表示）。"""
        if not self._inside_maya:
            self._refresh_maya_connections()
        self._refresh_blender_connections()

    # ---- 起動済みMaya/Blenderの列挙・接続先切替 ---------------------------

    # r78: 識別できた接続の記憶 {port: (label, pid)}。識別がタイムアウトしても
    # （Maya がシーン読込・レンダー・モーダル中で応答できない）一覧から消さず、
    # 前回のラベルに「…」を付けて残す。従来は 1 回の無応答で一覧から落ち、
    # 「Maya の数は変わらないのに更新のたびに増減する／送っても反応しない」に
    # 見えていた（2026-09-16 実機、mfm_maya.log）。
    def _refresh_maya_connections(self):
        """連携ポートを開いているMayaをスキャンし、識別情報つきで一覧化する。
        ソケットI/Oは全てワーカースレッドで行う（UIを止めない）。
        r78: スキャンが走行中なら重ねて走らせない（Maya の commandPort へ
        同時に複数接続すると応答が乱れる）。"""
        import threading
        if self._scan_running.get("maya"):
            return
        self._scan_running["maya"] = True

        def _run():
            items = []
            reported = []          # Maya が答えた userAppDir（UI 側で照合）
            try:
                from core.maya_bridge import (bridge_log, bridge_mod_path,
                                              is_module_installed,
                                              legacy_targets,
                                              APP_DIR_CODE, parse_app_dir)
                # モジュール属性を経由する（テストが差し替えられるように）
                ports, busy_ports = scan_ports()
                try:
                    bridge_log("scan: open ports=%r busy=%r / module=%r installed=%s legacy=%r"
                               % (ports, busy_ports, bridge_mod_path(),
                                  is_module_installed(), legacy_targets()))
                except Exception as _e:
                    _swallow(_e, "ui/main_window.py:879 _run")
                whos = {p: _dt.owner(p) for p in list(ports) + list(busy_ports)}
                # 裏で待っている Maya は、窓が出るまで無い物として扱う（見えない Maya へ送らない）
                hidden = {p for p, w in whos.items() if w and w[0] in _sb.MINE}
                ports, busy_ports = ([p for p in q if p not in hidden] for q in (ports, busy_ports))
                for port, (_l, _p) in list(self._known_conns["maya"].items()):
                    if whos.get(port) and _p != whos[port][0]:
                        self._known_conns["maya"].pop(port, None)   # 別の Maya に替わった
                for port in ports:
                    label = None
                    who = whos[port]
                    try:
                        ok, reply = _to_maya(port, who).send_python(
                            IDENTIFY_CODE, timeout=1.0)
                        # 応答にはスクリプト出力等が混入し得るため厳格に検証
                        # （生の応答をそのままラベルにするとレイアウトが壊れる）
                        parsed = parse_identify(reply) if ok else None
                        try:
                            bridge_log("port %d: ok=%s reply=%r parsed=%r"
                                       % (port, ok, (reply or "")[:120], parsed))
                        except Exception as _e:
                            _swallow(_e, "ui/main_window.py:892 _run")
                        pid = None
                        if parsed:
                            ver, scene, pid = parsed
                            pid = who[0] if who else pid
                            label = _dcc_name("Maya", ver, scene, port)
                            self._known_conns["maya"][port] = (label, pid)
                        # 見分けの問い合わせ以外は、選んだ・起動した Maya にだけ送る（2026-12-26）
                        if parsed and who in _dt.CHOSEN:
                            # r119: userSetup.py の «本当の置き場» は Maya に
                            # 聞く。既知フォルダ（OneDrive 等）が Maya の
                            # userAppDir と一致しない環境があり、推測で書くと
                            # «入れたのに効かない» になる。一度聞けば足りる。
                            if not reported:
                                try:
                                    ok2, rep2 = _to_maya(port, who).send_python(
                                        APP_DIR_CODE, timeout=1.0)
                                    d = parse_app_dir(rep2) if ok2 else None
                                    if d:
                                        # 照合は UI スレッドで（ダイアログを出し得る）
                                        reported.append(d)
                                except Exception as _e:
                                    _swallow(_e, "ui/main_window_dcc.py _run(appdir)")
                            # r146（ユーザー報告 2026-11-07「File メニューの Save Scene で
                            # エラーが出た」。文面は残っていなかった）: 接続できた Maya に
                            # «保存の見張り» を 1 回だけ入れる（core/maya_save_watch.py）。
                            # 保存の成否・理由・プロジェクトを記録し、失敗したら逃げ道を出す。
                            self._arm_save_watch(port, pid)
                            # r158: 使えるプラグインの一覧を先に取っておく（開く時に待たせない）
                            self._prefetch_avail(port, pid)
                            # 2026-12-16: その Maya に入っているツールの機能も先に調べる
                            self._prefetch_tools(port, pid)
                    except Exception:
                        pid = None
                    if label is None and port in self._known_conns["maya"]:
                        # 応答なし＝ビジー。前回の識別を保ち «…» を付ける
                        klabel, kpid = self._known_conns["maya"][port]
                        label, pid = klabel + " …", kpid
                    # (ポート, 表示ラベル, Mayaと確認できたか, PID, dcc)
                    items.append((port, label or f"Maya? (:{port})",
                                  label is not None, pid, "maya", who))
                # r146: 接続が «時間切れ» のポート（読み込み中などで accept が
                # 止まっている Maya）は、前回識別できていれば «…» 付きで残す。
                # 落とすと «2 台目を起動したら 1 台目が消えた» になる
                # （実機 2026-10-20 15:40、ユーザー報告「複数起動のコネクト
                # リスト追加のエラー」）。本当に閉じたポートは即«拒否»で返る
                # ので busy には入らない。
                for port in busy_ports:
                    if port in self._known_conns["maya"] and \
                            not any(it[0] == port for it in items):
                        klabel, kpid = self._known_conns["maya"][port]
                        items.append((port, klabel + " …", True, kpid, "maya", whos[port]))
                    elif whos[port] and whos[port] == self._bridge.who:
                        items.append((port, "Maya … (:%d)" % port, True, whos[port][0], "maya", whos[port]))
                for port in list(self._known_conns["maya"]):
                    if port not in ports and port not in busy_ports:
                        self._known_conns["maya"].pop(port, None)   # ポートが閉じた
            except Exception as _e:
                _swallow(_e, "ui/main_window.py:913 _run")
            finally:
                self._scan_running["maya"] = False
            _emit_if_alive(self._bridge_notify, "conn_list", items, "maya")
            if reported:
                # ワーカーからは UI を触らない。合図で画面側へ渡す（このスレッドで QTimer を作ると、
                # 動かないまま前の窓を掴んで Maya の終了まで残っていた、2026-12-26）。
                _emit_if_alive(self._bridge_notify, "app_dir", reported[0])

        threading.Thread(target=_run, daemon=True,
                         name="mfm-maya-scan").start()

    def _refresh_blender_connections(self):
        import threading
        if self._scan_running.get("blender"):
            return
        self._scan_running["blender"] = True

        def _run():
            items = []
            try:
                from core.maya_bridge import bridge_log
                ports = _bl.scan_open_ports()
                bridge_log("scan(blender): open ports=%r" % (ports,))
                for port in ports:
                    label = None
                    pid = None
                    who = _dt.owner(port)
                    if who and self._known_conns["blender"].get(port, (0, who[0]))[1] != who[0]:
                        self._known_conns["blender"].pop(port, None)   # 別の Blender に替わった
                    try:
                        ok, reply = _to_dcc("blender", port, who).send_python(
                            _bl.IDENTIFY_CODE, timeout=1.5)
                        parsed = parse_identify(reply) if ok else None
                        bridge_log("blender port %d: ok=%s reply=%r parsed=%r"
                                   % (port, ok, (reply or "")[:120], parsed))
                        if parsed:
                            ver, scene, pid = parsed
                            pid = who[0] if who else pid
                            label = _dcc_name("Blender", ver, scene, port)
                            self._known_conns["blender"][port] = (label, pid)
                    except Exception as _e:
                        _swallow(_e, "ui/main_window.py:948 _run")
                    if label is None and port in self._known_conns["blender"]:
                        klabel, kpid = self._known_conns["blender"][port]
                        label, pid = klabel + " …", kpid
                    items.append((port, label or f"Blender? (:{port})",
                                  label is not None, pid, "blender", who))
                for port in list(self._known_conns["blender"]):
                    if port not in ports:
                        self._known_conns["blender"].pop(port, None)
            except Exception as _e:
                _swallow(_e, "ui/main_window.py:958 _run")
            finally:
                self._scan_running["blender"] = False
            _emit_if_alive(self._bridge_notify, "conn_list", items, "blender")

        threading.Thread(target=_run, daemon=True, name="mfm-blender-scan").start()

    def _on_conn_list(self, items, dcc: str = None):
        """接続一覧の反映（DCC ごとのコンボへ）。items の第5要素が dcc。
        空リストは dcc 引数で判別（スキャン側が emit 時に渡す）。"""
        if dcc is None:
            dcc = items[0][4] if items and len(items[0]) > 4 else "maya"
        combo = self._bl_conn_combo if dcc == "blender" else getattr(self, "_conn_combo", None)
        if combo is None:
            return
        bridge = self._bl_bridge if dcc == "blender" else self._bridge
        cur_port = bridge.port
        whos = {it[0]: (it[5] if len(it) > 5 else _dt.who_of(it[3])) for it in items}
        self.__dict__.setdefault("_conn_whos", {})[dcc] = whos
        if bridge.who and not bridge.is_same() and self._launch_claim(dcc) is None:
            bridge.set_port(cur_port)          # 別の相手へは切り替えない。次に送る時に聞く
            self.statusBar().showMessage(tr("つないでいた %s が閉じました", "The connected %s was closed")
                                         % self._dcc_label(dcc), 8000)
        combo.blockSignals(True)
        combo.clear()
        claim_empty = self._launch_claim(dcc)
        if not items and claim_empty is not None:
            # r138: 起動直後はまだ 1 つも見つからない。«なし» と言い切らず、
            # これから来ることを表示する（コンボと bridge のポートもさせない）。
            combo.addItem(tr("起動中… (:%d)", "starting… (:%d)") % claim_empty,
                          claim_empty)
            combo.setEnabled(True)
            combo.setCurrentIndex(0)
        elif not items:
            combo.addItem(tr("（%s なし）", "(no %s)") % self._dcc_label(dcc), None)
            combo.setEnabled(False)
            # r119: «起動しているのに出ない» が一番多い詰まり方なので、
            # 原因と次の一手をここで示す（メニューまで辿り着けない人が多い）
            if dcc != "blender":
                combo.setToolTip(tr(
                    "起動中の Maya が見つかりません。\n"
                    "連携ポートは Maya の起動時に開きます。Manager より先に\n"
                    "起動した Maya は、ツール →「起動中の Maya を今すぐ接続...」\n"
                    "で、再起動せずに接続できます。",
                    "No running Maya found.\n"
                    "The bridge port opens when Maya starts. For a Maya that\n"
                    "was already running, use Tools > \u201cConnect a running\n"
                    "Maya now...\u201d to connect without restarting it."))
        else:
            if dcc != "blender":
                combo.setToolTip("")
            combo.setEnabled(True)
            pids = {it[0]: it[3] for it in items if it[3]}
            if dcc == "blender":
                self._bl_conn_pids = pids
            else:
                self._conn_pids = pids
                if getattr(self, "_standby", None) is not None:
                    self._standby.track(pids.values())
            sel = -1
            claim = self._launch_claim(dcc)      # r138: 起動中の予約
            claim_idx = -1
            cinfo = (getattr(self, "_launch_claims", None) or {}).get(dcc) or {}
            claim_pid = cinfo.get("pid")
            # 起動した Maya が動いているなら、pid が同じ物だけを当人とする（同じ頃に人が開いた Maya と間違えない）
            sure = bool(_dt.born(claim_pid))
            known = cinfo.get("known") or {}
            before = cinfo.get("ports") or set(known)
            others = cinfo.get("others") or set()
            newcomer_idx = -1                    # r146: 起動後に新しく現れた Maya
            for i, it in enumerate(items):
                port, label, identified = it[0], it[1], it[2]
                pid = it[3] if len(it) > 3 else None
                combo.addItem(label, port)
                combo.setItemData(i, label, Qt.ToolTipRole)
                if bridge.who and whos.get(port) == bridge.who:
                    sel = i
                if claim is not None and port == claim and identified and not (sure and pid != claim_pid):
                    claim_idx = i
                if claim is not None and identified and newcomer_idx < 0:
                    if claim_pid and pid and int(pid) == int(claim_pid):
                        newcomer_idx = i         # 起動したプロセスそのもの
                    elif sure:
                        pass
                    elif pid and int(pid) in others:
                        pass                     # r152: 先に起動した別の Maya
                    elif port not in before:
                        newcomer_idx = i         # 起動の後に現れた顔
                    elif pid and known.get(port) and int(known.get(port)) != int(pid):
                        # 同じポートで PID が変わった（閉じて開き直した）。
                        # r152: 前の PID が分からない時は «前からいた» と見る
                        newcomer_idx = i
            if claim is not None and claim_idx < 0 and newcomer_idx >= 0:
                # r146: 予約したポートには来なかったが、起動した当人（PID 一致）
                # か、起動の後に新しく現れた Maya がいる。そちらを採る。
                # 前の Maya が閉じかけでポートを掴んだままだと、新しい Maya は
                # 隣のポートを開く（実機 2026-10-20: :20261 → :20262）。
                claim = int(combo.itemData(newcomer_idx))
                claim_idx = newcomer_idx
                try:
                    from core.maya_bridge import bridge_log
                    bridge_log("claim: 予約 :%s には来ず、新しく現れた :%d を採る"
                               % (cinfo.get("port"), claim))
                except Exception:
                    pass
            if claim is not None:
                if claim_idx >= 0:
                    # r138: 起動した当人が出てきた。ここへ向けて予約を終える。
                    sel = claim_idx
                    self._clear_launch_claim(dcc)
                    self._launched_is(int(claim), whos.get(claim), dcc)
                    self.statusBar().showMessage(
                        tr("%s 起動完了。接続先を切替: %s",
                           "%s is up. Connection switched: %s")
                        % (self._dcc_label(dcc), combo.itemText(sel)), 8000)
                else:
                    # r138: **まだ来ていない。別の %s へ勝手に乗り換えない。**
                    # 従来はここで一覧の先頭へ落ち、起動したはずの側ではない
                    # Maya へ送る状態になっていた。
                    sel = combo.count()
                    combo.addItem(tr("起動中… (:%d)", "starting… (:%d)")
                                  % claim, claim)
                    combo.setItemData(
                        sel, tr("起動した %s の準備ができ次第ここへ繋がります",
                                "Will connect here once the launched %s is ready")
                        % self._dcc_label(dcc), Qt.ToolTipRole)
            elif sel < 0:
                combo.insertItem(0, tr("（%s を選択）", "(choose a %s)") % self._dcc_label(dcc), None)
                combo.setItemData(0, tr("送り先の %s を選びます。選ばずに送る時は、送る前に聞きます",
                                        "Choose the %s to send to. If none is chosen, you are asked before sending")
                                  % self._dcc_label(dcc), Qt.ToolTipRole)
                sel = 0
            elif combo.itemData(sel) != cur_port:
                bridge.set_port(combo.itemData(sel), bridge.who)
            combo.setCurrentIndex(sel)
        combo.blockSignals(False)
        # r146: 次の起動予約のために «今の顔ぶれ» {port: pid} を覚える
        try:
            last = getattr(self, "_last_conn_items", None)
            if last is None:
                last = self._last_conn_items = {}
            last[dcc] = {it[0]: (it[3] if len(it) > 3 else None)
                         for it in (items or []) if it[2]}
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _on_conn_list(remember)")

    def _on_conn_changed(self, idx: int, dcc: str = None):
        dcc = dcc or self._dcc
        combo = self._bl_conn_combo if dcc == "blender" else getattr(self, "_conn_combo", None)
        if combo is None:
            return
        port, name = combo.itemData(idx), combo.itemText(idx)
        if port is None:
            return
        # r138: 手で選び直したなら、起動予約よりユーザーの意思を優先する。
        if self._launch_claim(dcc) not in (None, int(port)):
            self._clear_launch_claim(dcc)
        who = self.__dict__.get("_conn_whos", {}).get(dcc, {}).get(int(port)) or _dt.owner(port)
        if who is None:
            self._rescan(dcc)                     # もう閉じている
            return
        self._choose_dcc(port, who, dcc)
        self.statusBar().showMessage(
            tr("%s 接続先を切替: %s", "%s connection switched: %s")
            % (self._dcc_label(dcc), name))

    def _focus_connected_dcc(self):
        if self._dcc == "blender":
            who = self._bl_bridge.who
            pid = who[0] if who else None
            self._focus_pid_window(pid, "Blender", self._refresh_blender_connections)
        else:
            self._focus_connected_maya()

    def _install_freeze_watchdog(self):
        """フリーズ見張り（r146 で ui/freeze_watchdog.py へ分離）。"""
        from ui.freeze_watchdog import install
        install(self)

    BRIDGE_PROMPT_KEY = "maya_bridge_prompt"      # "" / "later" / "never" / "done"
    # 場所の食い違いを聞くのは 1 セッションに 1 回だけ（クラス属性＝既定値）
    _bridge_mismatch_asked = False

    def _maybe_offer_maya_bridge(self):
        """未導入なら «こちらから» 連携の導入を持ちかける（r119）。

        従来はツールメニューの奥にあり、存在に気付けなかった。
        「入れたつもりがない」まま «起動済みの Maya が出ない» に悩む経路を
        断つのが目的。«今後聞かない» を選べば二度と出さない。"""
        try:
            from core.maya_bridge import (outdated_targets,
                                          ineffective_versions,
                                          installed_versions)
            stale = outdated_targets()
            # r120: «効くか» で判断する。Maya は共通とバージョン別の
            # userSetup.py を «両方» 実行するので、どちらかに入っていれば
            # 効く（r119c の「最初の 1 つだけ」は誤りだった）。
            dead = ineffective_versions() if installed_versions() else []
            if not stale and not dead:
                return
            answer = str(self._sm.get(self.BRIDGE_PROMPT_KEY, "") or "")
            if not stale and answer in ("never", "done"):
                return
            # r146: «古い» のが旧方式のブロック（v3/v4 — 動いてはいる）だけ
            # なら、「今後聞かない」を尊重する。壊れた版（v0〜v2: Maya 側で
            # NameError になりポートが開かない）だけは入れ直すまで毎回知らせる。
            if stale and answer == "never":
                from core.maya_bridge import installed_snippet_version
                broken = [t for t in stale
                          if (installed_snippet_version(t) or 0) < 3]
                if not broken:
                    return
            box = QMessageBox(self)
            box.setWindowTitle(tr("Maya連携のセットアップ", "Set Up Maya Bridge"))
            if stale:
                # r119b: 0.9.2 が書いた版は Maya 側で NameError になり、
                # «入っているのにポートが開かない» 状態だった。入れ直さない
                # 限り直らないので «未導入» とは別の文言で必ず知らせる。
                # r146: 旧方式（userSetup.py にブロックを挟む）は Maya 側の
                # ファイルを壊す事故を起こしたので、残っていれば必ず
                # モジュール方式へ移行させる（ブロックはバックアップを
                # 取って取り除く）。
                box.setText(tr(
                    "Maya 連携の設定が «古い方式» のままです。\n\n"
                    "古い方式は Maya の userSetup.py に直接書き込んでいました。\n"
                    "新しい方式は Maya のモジュール機構を使い、マネージャー専用の\n"
                    "ファイルだけを置きます（userSetup.py には触りません）。\n"
                    "更新すると、userSetup.py に残っている古いブロックは\n"
                    "バックアップを取ってから取り除きます。\n\n"
                    "今すぐ更新しますか？",
                    "The Maya bridge installed here uses the OLD method.\n\n"
                    "The old method wrote directly into Maya's userSetup.py.\n"
                    "The new one uses Maya's module mechanism and only places\n"
                    "the manager's own files (userSetup.py is left alone).\n"
                    "Updating removes the old block from userSetup.py after\n"
                    "taking a backup.\n\n"
                    "Update it now?"))
            else:
                where = "/".join(dead) if dead else ""
                box.setText(tr(
                    "Maya 連携が効いていないバージョンがあります: %s\n\n"
                    "設定すると、マネージャー以外から起動した Maya も\n"
                    "「接続:」リストに出て、ファイルを送れるようになります。\n\n"
                    "今すぐ設定しますか？",
                    "The Maya bridge is not active for: %s\n\n"
                    "Once set up, Mayas launched outside this manager also\n"
                    "appear in the Connect list so you can send files to them.\n\n"
                    "Set it up now?") % (where or tr("（未設定）", "(not set up)")))
            yes = box.addButton(tr("設定する", "Set up"), QMessageBox.AcceptRole)
            later = box.addButton(tr("あとで", "Later"), QMessageBox.RejectRole)
            box.addButton(tr("今後聞かない", "Don't ask again"),
                          QMessageBox.DestructiveRole)
            box.exec_() if hasattr(box, "exec_") else box.exec()
            clicked = box.clickedButton()
            if clicked is yes:
                self._sm.set(self.BRIDGE_PROMPT_KEY, "later")
                self._install_maya_bridge()
            elif clicked is later:
                self._sm.set(self.BRIDGE_PROMPT_KEY, "later")
            else:
                self._sm.set(self.BRIDGE_PROMPT_KEY, "never")
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _maybe_offer_maya_bridge")

    def _install_maya_bridge(self):
        """連携スニペットの書き込み（r119: 場所と対象を選ばせる）。

        セットアップ時に Maya が起動していないことの方が多いので、
        «Maya に聞く» に頼らず «実在するバージョンフォルダ» で決める。
        後で Maya が繋がった時の食い違いは
        _check_bridge_location_against_maya() が拾う。"""
        from ui.maya_bridge_dialog import MayaBridgeDialog
        from core.maya_bridge import install_bridge, remove_legacy_block
        dlg = MayaBridgeDialog(self)
        # モーダルのまま（例外）: 選んだ «書き込み先» を受け取って
        # その場でモジュール（.mod ＋ 専用 userSetup.py）を書く。
        # r146: 既存の userSetup.py には書き込まない。旧方式のブロックが
        # 残っていれば（バックアップを取って）取り除くだけ。
        ret = dlg.exec_() if hasattr(dlg, "exec_") else dlg.exec()
        if not ret:
            return
        targets = dlg.selected_targets()
        if not targets:
            QMessageBox.information(
                self, tr("Maya連携", "Maya Bridge"),
                tr("書き込み先が選ばれていません。",
                   "No install target was selected."))
            return
        written, failed, cleaned, warn = [], [], [], []
        for ver in targets:
            try:
                written.append(install_bridge(ver))
            except Exception as e:
                failed.append("%s: %s" % (ver or tr("共通", "all"), e))
                continue
            # 旧方式のブロックが残っていれば取り除く。失敗しても連携自体は
            # 入っているので «失敗» ではなく «注意» として知らせる。
            try:
                p = remove_legacy_block(ver)
                if p:
                    cleaned.append(p)
            except Exception as e:
                warn.append("%s" % e)
        if written:
            self._sm.set(self.BRIDGE_PROMPT_KEY, "done")
        if failed:
            QMessageBox.critical(
                self, tr("インストール失敗", "Install Failed"),
                "\n".join(failed))
            return
        msg = tr("インストールしました:\n%s\n\n"
                 "書き込んだのはマネージャー専用のファイルだけです\n"
                 "（Maya の userSetup.py には書き込んでいません）。\n"
                 "次回以降に起動した Maya が自動で接続可能になります。\n"
                 "今 開いている Maya は「起動中の Maya を今すぐ接続...」で繋げます。",
                 "Installed:\n%s\n\nOnly the manager's own files were written\n"
                 "(Maya's userSetup.py was not modified).\n"
                 "Mayas launched from now on will be connectable automatically.\n"
                 "For a Maya that is already running, use "
                 "\u201cConnect a running Maya now...\u201d.") % "\n".join(written)
        if cleaned:
            msg += "\n\n" + tr(
                "古い方式のブロックを取り除きました（バックアップ: 同じ場所の "
                "userSetup.py.mfm_bak_*）:\n%s",
                "Removed the old-style block (backup: userSetup.py.mfm_bak_* "
                "next to it):\n%s") % "\n".join(cleaned)
        if warn:
            msg += "\n\n" + tr(
                "注意: 古い方式のブロックを取り除けませんでした。\n%s\n"
                "連携は新しい方式で入っています。古いブロックは手で消しても構いません。",
                "Note: the old-style block could not be removed.\n%s\n"
                "The bridge is installed with the new method; you may delete "
                "the old block by hand.") % "\n".join(warn)
        QMessageBox.information(self, tr("完了", "Done"), msg)

    def _check_bridge_location_against_maya(self, reported_dir: str):
        """Maya が繋がった時、«連携を入れた場所» と Maya の設定フォルダが
        食い違っていないか確かめる（r119）。

        セットアップは Maya 未起動で行われることが多く、その時点では
        場所を確定できない。食い違っていれば «効かない連携» が残るので、
        繋がった今こそ気付かせる。聞くのは 1 回だけ。"""
        from core.maya_bridge import (installed_targets, maya_app_dir,
                                      set_maya_app_dir, is_usersetup_installed)
        try:
            if not reported_dir or self._bridge_mismatch_asked:
                return
            before = maya_app_dir()
            if os.path.normcase(os.path.normpath(before)) == \
                    os.path.normcase(os.path.normpath(reported_dir)):
                return
            had = bool(installed_targets())      # 前の場所に入っていたか
            set_maya_app_dir(reported_dir, confirmed=True)
            if is_usersetup_installed(None) or installed_targets():
                return                           # 新しい場所にも既に入っている
            self._bridge_mismatch_asked = True
            if not had:
                return                           # そもそも未導入なら初回案内に任せる
            ret = QMessageBox.question(
                self, tr("Maya連携の場所", "Maya Bridge Location"),
                tr("接続した Maya は別の設定フォルダを使っています。\n\n"
                   "　連携を入れた場所: %s\n"
                   "　この Maya の場所: %s\n\n"
                   "このままでは連携が効きません。こちらにも入れますか？",
                   "The Maya that just connected uses a different user folder.\n\n"
                   "　Bridge installed in: %s\n"
                   "　This Maya uses:      %s\n\n"
                   "The bridge will not work as is. Install it there too?")
                % (before, reported_dir),
                QMessageBox.Yes | QMessageBox.No)
            if ret == QMessageBox.Yes:
                self._install_maya_bridge()
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _check_bridge_location_against_maya")

    def _connect_running_maya(self):
        """«既に起動している» Maya を、再起動せずに接続リストへ出す（r119）。

        userSetup.py のスニペットは «次回の Maya 起動から» しか効かない。
        作業中の Maya に後からポートを開かせる手段は commandPort だけで、
        その commandPort がまだ無いので外からは一切触れない。
        → スクリプトエディタに貼る 1 本を渡すのが唯一の道。"""
        from core.maya_bridge import open_port_snippet
        code = open_port_snippet()
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("起動中の Maya を今すぐ接続",
                              "Connect a running Maya now"))
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(tr(
            "作業中の Maya は、再起動しないと連携ポートが開きません。\n"
            "下のコードを Maya のスクリプトエディタ（Python タブ）へ貼って\n"
            "実行すると、その場で接続できるようになります。\n"
            "（シーンには一切影響しません）",
            "A Maya that is already running has no bridge port until it is\n"
            "restarted. Paste the code below into Maya's Script Editor\n"
            "(Python tab) and run it to connect right away.\n"
            "(It does not touch your scene.)")))
        box = QTextEdit(dlg)
        box.setPlainText(code)
        box.setReadOnly(True)
        box.setLineWrapMode(QTextEdit.NoWrap)
        fit_minimum(box, 560, 220)
        lay.addWidget(box)
        row = QHBoxLayout()
        row.addStretch()
        copy_btn = face(QPushButton(dlg), tr("📋 コピー", "📋 Copy"))
        copy_btn.setAutoDefault(False)
        rescan_btn = face(QPushButton(dlg), tr("🔄 貼り付けた — 再スキャン",
                                    "🔄 Pasted — rescan"))
        rescan_btn.setAutoDefault(False)
        close_btn = QPushButton(tr("閉じる", "Close"), dlg)
        close_btn.setAutoDefault(False)
        row.addWidget(copy_btn)
        row.addWidget(rescan_btn)
        row.addWidget(close_btn)
        lay.addLayout(row)

        def _copy():
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(code)
            self.statusBar().showMessage(
                tr("コードをコピーしました。Maya のスクリプトエディタで実行してください。",
                   "Copied. Run it in Maya's Script Editor."), 8000)
        copy_btn.clicked.connect(_copy)
        rescan_btn.clicked.connect(self._refresh_maya_connections)
        close_btn.clicked.connect(dlg.accept)
        _copy()                      # 開いた時点でクリップボードへ入れておく
        # r119: 非モーダル。Maya へ貼りに行って戻ってくる窓なので、
        # 開いている間マネージャーが固まるのは具合が悪い。
        from ui.dialog_util import show_tool_window
        show_tool_window(self, "_connect_running_dlg", lambda: dlg)

    def _focus_connected_maya(self):
        """接続中のMayaのウィンドウを最前面に出す（Windows専用）。
        PIDは接続スキャン時の識別応答から取得済み。"""
        who = self._bridge.who
        pid = who[0] if who else None
        self._focus_pid_window(pid, "Maya", self._refresh_maya_connections)

    def _focus_pid_window(self, pid, app_name: str, rescan, quiet: bool = False):
        """PID からそのアプリのメインウィンドウを最前面へ（Windows 専用）。

        quiet=True は «送信のついで» の自動最前面化用（r141）。
        失敗しても黙って諦める——本体の操作は成功しているので、
        ここのつまずきでメッセージを出したり再スキャンを走らせたりしない。"""
        if not pid:
            if quiet:
                return
            self.statusBar().showMessage(
                tr("%sのPIDが未取得です。⟳で再スキャンしてください。",
                   "%s PID unknown. Rescan with ⟳ first.") % app_name)
            rescan()
            return
        if os.name != "nt":
            return
        try:
            import ctypes
            import ctypes.wintypes as wt
            u32 = ctypes.windll.user32
            found = []

            @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            def _enum(hwnd, _lp):
                wpid = wt.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                # 可視のトップレベル（オーナー無し）＝メインウィンドウ候補
                if (wpid.value == pid and u32.IsWindowVisible(hwnd)
                        and not u32.GetWindow(hwnd, 4)):   # GW_OWNER=4
                    found.append(hwnd)
                return True

            u32.EnumWindows(_enum, 0)
            if not found:
                if not quiet:
                    self.statusBar().showMessage(
                        tr("%sのウィンドウが見つかりません（PID %d）",
                           "%s window not found (PID %d)") % (app_name, pid))
                return
            hwnd = found[0]
            if u32.IsIconic(hwnd):
                u32.ShowWindowAsync(hwnd, 9)    # SW_RESTORE。ShowWindow は、止まった相手の返事を待ってしまう
            u32.SetForegroundWindow(hwnd)
        except Exception as e:
            if quiet:
                return
            self.statusBar().showMessage(
                tr("最前面化に失敗: %s", "Failed to bring to front: %s") % e)

    def _bridge_send_async(self, code: str, label: str, timeout: float = 6.0,
                           bridge=None):
        """送信〜応答待ちをワーカースレッドで行う（UIを絶対に止めない）。
        Mayaがビジーだと commandPort の応答は数秒〜返ってこないことがあり、
        UIスレッドで recv を待つとクリックのたびにフリーズする。"""
        import threading
        import time as _t
        bridge = bridge or self._bridge
        # r145: «同じコードを短時間に二度送ったら捨てる» という時間窓の栓は
        # 撤去した。1 操作 = 1 実行は «操作 ID による冪等化»（core/dcc_log）で
        # 保証する。時間窓はユーザーの正当な連続実行まで握りつぶすうえ、
        # そもそも «2 回来ること» を前提にした対症療法だった。
        # r141: «送った先のウィンドウを最前面に»（ユーザー指示 2026-10-08）。
        # DCC へ実際に渡るのはここだけなので、開く/インポート/リファレンス/
        # 保存/書き出し/スクリプト実行のどの経路でもここを通る。
        self._raise_sent_dcc(bridge)
        # r119e: «実際に DCC へ渡る» のはここだけ。予約を «実行中» に昇格させる。
        # r120: «どのポートへ送ったか» を覚えて、終わったかを見張る。
        # 応答待ちだけに頼ると、応答が返らない «開く» の後に印が
        # 残り続け、以後 Maya へ何も送れなくなっていた（実機 2026-10-02）。
        # r146（2026-11-16）: 印は送り先（ポート）ごと（_dcc_promote_arm）。
        self._dcc_promote_arm(bridge)
        sent_port = self._dcc_port_of(bridge)
        import copy
        to = copy.copy(bridge)            # 送る前に接続先を替えても、押した時の相手へ送る

        def _run():
            ok, reply = to.send_python(code, timeout=timeout, tag=label)
            # r146（2026-11-16）: 先に «どの送り先の結果か» を届ける（同じスレッドから出した
            # 合図は出した順に届く）。印を落とすのはこちらの受け手。
            self._bridge_notify.done_at.emit(int(sent_port or 0), bool(ok),
                                             reply is not None)
            self._bridge_notify.done.emit(ok, label, reply)

        threading.Thread(target=_run, daemon=True,
                         name="mfm-dcc-send").start()

    RAISE_ON_SEND_KEY = "dcc_raise_on_send"

    def _raise_sent_dcc(self, bridge):
        """送信先の DCC を最前面へ（r141）。設定で切れる。"""
        try:
            if not bool(self._sm.get(self.RAISE_ON_SEND_KEY, True)):
                return
            is_bl = isinstance(bridge, _bl.BlenderBridge)
            pids = self._bl_conn_pids if is_bl else self._conn_pids
            who = getattr(bridge, "who", None)
            pid = who[0] if who else pids.get(getattr(bridge, "port", None))
            self._focus_pid_window(pid, "Blender" if is_bl else "Maya",
                                   lambda: None, quiet=True)
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _raise_sent_dcc")

    def _arm_save_watch(self, port, pid):
        """接続できた Maya に «保存の見張り» を入れる（Maya ごとに 1 回。スキャンの
        スレッドから呼ばれる）。"""
        from core.diag import diag_off
        if diag_off("no_save_watch") or not pid:
            return
        armed = self.__dict__.setdefault("_save_watch_armed", set())
        key = (int(port), int(pid))
        if key in armed:
            self._push_p4_table(port, key)      # r149: 接続の表が変わっていれば渡し直す
            return
        try:
            from core.maya_bridge import bridge_log
            from core.maya_save_watch import install_code, log_path
            from core.i18n import current_lang
            lang = current_lang()
            ok, rep = _to_maya(port, _dt.who_of(pid)).send_python(install_code(log_path(), lang),
                                                   timeout=1.5)
            bridge_log("save-watch port %s pid %s: ok=%s reply=%r"
                       % (port, pid, ok, (rep or "")[:80]))
            if ok and rep and "save-watch" in str(rep):
                armed.add(key)
                self._push_p4_table(port, key)
            elif ok:
                # r157（実機 2026-12-02）: Maya が読み込み中だと、送れても応答が空のまま
                # 返る。見張りは後で入るが、«入った» と数えず、接続の表も渡らなかった。
                # 次のスキャンが来るとは限らないので、少し待って自分で入れ直す
                # （見張りの入れ直しは «already» を返すだけで害が無い）。
                self._retry_arm_save_watch(port, pid)
        except Exception as _e:
            # r154: 見張りを入れられなかった事を必ず記録に残す（v0.9.29 は配布版だけ
            # 見張りのコードが作れず、何も記録されないまま Maya 側の確認が全部消えていた）
            try:
                from core.maya_bridge import bridge_log
                bridge_log("save-watch port %s pid %s: FAILED %r" % (port, pid, _e))
            except Exception:
                pass
            _swallow(_e, "ui/main_window_dcc.py _arm_save_watch")

    ARM_RETRY_SEC = 5.0
    ARM_RETRY_MAX = 24          # 最大 2 分

    def _retry_arm_save_watch(self, port, pid):
        import threading
        tries = self.__dict__.setdefault("_save_watch_tries", {})
        key = (int(port), int(pid))
        n = tries.get(key, 0) + 1
        tries[key] = n
        if n > self.ARM_RETRY_MAX:
            return
        t = threading.Timer(self.ARM_RETRY_SEC,
                            lambda: self._arm_save_watch(port, pid))
        t.daemon = True
        t.start()

    def _push_p4_table(self, port, key):
        """Perforce の接続（どのフォルダがどのワークスペースか）を Maya へ渡す（r149）。

        Maya 側の «チェックアウトして保存» がこの表から p4 の引数を組む
        （core/maya_save_watch.py）。ワークスペースの一覧は起動の少し後に揃うので、
        中身が変わった時だけ渡し直す。ここでは通信をしない（今わかっている分だけ）。"""
        try:
            from core.integrations import get_manager
            from core.maya_save_watch import p4_table, p4_table_code
            prov = next((x for x in get_manager().providers
                         if getattr(x, "key", "") == "p4"), None)
            table = p4_table(prov) if prov is not None else {}
            sent = self.__dict__.setdefault("_p4_table_sent", {})
            sig = repr(sorted(table.items()))
            if sent.get(key) == sig:
                return
            ok, rep = _to_maya(port, _dt.who_of(key[1])).send_python(p4_table_code(table), timeout=1.5)
            if ok and rep and "p4-table" in str(rep):
                sent[key] = sig
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _push_p4_table")

    def _on_bridge_done(self, ok: bool, label: str, reply):
        # r119e/r119i: «実行中» の印を落とすのは **応答が返った時だけ**。
        # reply is None は «送れたが応答が無い»＝DCC がまだ処理中
        # （シーン読込中・確認ダイアログ待ち）であって «終わった» ではない。
        # ここで落とすと、ダイアログを出している最中に次の «開く» を送れて
        # しまい、confirmDialog の入れ子イベントループの中でシーンの
        # 読み込みが走って Maya ごと固まる（実機 2026-10-02）。
        # 送れなかった時は実行されていないので落とす。
        # r146（2026-11-16）: 落とすのは «その送り先の分だけ»。ここ（done）は送り先を
        # 知らないので、_on_dcc_sent_done（done_at の受け手）で落とす。
        # 以前はどの送り先の応答でも «全部» 落としていたので、別の Maya の
        # 応答で、読み込み中の Maya の印まで消えていた。
        # r146: 操作の結果（成功・エラーの文面）を記録に残す。以前は送った
        # ことしか残らず、«何が起きたか» を後から確かめられなかった。
        if label:
            try:
                from core.maya_bridge import bridge_log
                bridge_log("result tag=%r ok=%s reply=%r" % (label, ok, str(reply)[:500]))
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _on_bridge_done(log)")
        # r145: «同じ操作 ID が 2 回届いた» ＝ 配送が重複している証拠。
        # ユーザーには何も出さない（操作は 1 回しか起きていない）が、
        # 原因調査のためログには必ず残す。
        if isinstance(reply, str) and reply.strip() == "Duplicate":
            try:
                from ui.browser_panel import _mfm_log
                _mfm_log("dcc-send: DCC 側で重複配送を破棄（同じ操作 ID の 2 通目）"
                         " label=%r" % (label,))
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _on_bridge_done(dup log)")
            return
        # r149: «開けたが、読み込み中に Maya がエラーを出した»。失敗ではないので
        # «連携エラー» にしない。
        # r150: どうするかは Manager で聞く（Maya 側ではダイアログを出さない）。
        if ok:
            try:
                from core import maya_open_guard as _og
                _info = _og.parse(reply)
                _unl = _og.parse_unlock(reply)
                _arn = _og.parse_arnold(reply)
            except Exception as _e:
                _info = _unl = _arn = None
                _swallow(_e, "ui/main_window_dcc.py _on_bridge_done(open guard)")
            if _info:
                _nm = label.split(" ", 1)[1] if " " in label else label
                self.statusBar().showMessage(_og.status_text(_nm, _info))
                if _info[1] == "pending" and _info[2]:
                    self._ask_unlock_after_open(
                        int(getattr(self, "_last_done_port", 0) or 0), _info[2], _info[0],
                        arnold=(_info[3] == "a"))
                return
            if _unl:
                self._show_unlock_result(label, _unl)
                return
            if _arn:
                self._show_arnold_result(label, _arn)
                return
            if isinstance(reply, str) and reply.startswith("saved:"):
                # r150: Manager から行った保存は、Manager で «終わった» と分かるように
                # r158（2026-11-29 動画の撮影で発見）: «選択を書き出し» でも «保存しました» と
                # 出ていた。書き出しの時は «書き出しました» と出す。
                _exp = str(label).startswith(tr("選択を書き出し", "Export Selection"))
                self.statusBar().showMessage(
                    (tr("書き出しました: %s", "Exported: %s") if _exp
                     else tr("保存しました: %s", "Saved: %s")) % reply[len("saved:"):].strip())
                return
        if ok:
            msg = tr("送信: %s", "Sent: %s") % label
            if reply is None:
                # r78: 送れたが応答が無い＝DCC 側がビジー（シーン読込中・レンダー中・
                # ダイアログ表示中）。黙っていると「何も反応しない」に見える。
                msg += tr("  — 応答なし（DCC 側が処理中かダイアログ待ちです。DCC の画面を確認してください）",
                          "  — no reply (the DCC is busy or waiting on a dialog; check its window)")
            elif reply and reply not in ("None", "0", "1"):
                msg += f"  →  {str(reply)[:120]}"
            self.statusBar().showMessage(msg, 15000 if reply is None else 0)
            if reply and str(reply).startswith("Error:"):
                QMessageBox.warning(self, tr("連携エラー", "Bridge Error"),
                                    "%s\n\n%s" % (label, str(reply)[:1500]))
        else:
            QMessageBox.critical(
                self, tr("連携エラー", "Bridge Error"), str(reply))

    # ---- Blender 連携（r65） -------------------------------------------------

    def _blender_send_or_prompt(self, code: str, label: str, log=None, opens=False) -> bool:
        """log=(操作名, パス) を渡すと Blender 側の Info エディタにログを残す（r88）。"""
        if log:
            from core.dcc_log import wrap_blender, new_op_id
            code = wrap_blender(code, log[0], log[1],
                                op_id=getattr(self, "_dcc_op_id", "") or new_op_id())
        if self._bl_bridge.is_connected(timeout=0.3):
            self.statusBar().showMessage(
                tr("Blenderへ送信中: %s …", "Sending to Blender: %s …") % label)
            self._bridge_send_async(code, "Blender: " + label, timeout=8.0,
                                    bridge=self._bl_bridge)
            return True
        arm, self._dcc_arm = getattr(self, "_dcc_arm", None), None    # 送れていないので «実行中» ではない
        op = {"app": "blender", "code": code, "label": "Blender: " + label, "log": log, "gate": None,
              "arm": arm, "opens": opens}
        if (self._bl_bridge.who and self._bl_bridge.is_same()) or not self._ask_target(op):
            self._offer_launch(op)
        return False

    def _blender_open(self, path: str):
        self._blender_send_or_prompt(_bl.code_open(path),
                                     tr("開く %s", "Open %s") % Path(path).name,
                                     log=(tr("開く", "Open"), path), opens=True)

    def _blender_import(self, path: str):
        self._blender_send_or_prompt(_bl.code_import(path),
                                     tr("インポート %s", "Import %s") % Path(path).name,
                                     log=(tr("インポート", "Import"), path))

    def _blender_link(self, path: str):
        self._blender_send_or_prompt(_bl.code_link(path),
                                     tr("リンク %s", "Link %s") % Path(path).name,
                                     log=(tr("リンク", "Link"), path))

    def _detect_blender(self):
        """設定 blender_exe（ユーザー指定）＋自動検出（標準配置・他ドライブ・
        レジストリ・Store エイリアス）。結果は mfm_startup.log にも残す（r71）。"""
        from ui.browser_panel import _mfm_timeline
        extra = [self._sm.get("blender_exe", "") or ""]
        try:
            installs = find_installed_blender_versions(extra)
        except Exception as e:
            installs = []
            _mfm_timeline("blender detect error: %r" % (e,))
        try:
            from core.blender_version import detection_report
            _mfm_timeline("blender detect: " + detection_report(extra, installs).replace("\n", " | "))
        except Exception as _e:
            _swallow(_e, "ui/main_window.py:1302 _detect_blender")
        return installs

    def _locate_blender(self):
        """ツールメニュー「Blender の場所を指定...」: 自動検出で出ない Blender
        （標準外の場所／ポータブル版）の blender.exe を設定 blender_exe に記憶し、
        バージョン一覧とバッジのアイコンを更新する。"""
        start = ""
        if self._blender_inst:
            start = str(self._blender_inst.executable.parent)
        path, _ = pick_open_file(
            self, tr("blender.exe を選択", "Select blender.exe"), start,
            "Blender (blender.exe blender);;All (*)")
        if not path:
            return
        self._sm.set("blender_exe", path, save=True)
        self._blender_installs = self._detect_blender()
        self._populate_version_combos()
        # 指定したものを選択
        for i in range(self._blender_combo.count()):
            d = self._blender_combo.itemData(i)
            if isinstance(d, BlenderInstallation) and \
                    str(d.executable).lower() == os.path.normpath(path).lower():
                self._blender_combo.setCurrentIndex(i)
                self._blender_inst = d
                break
        try:
            m_exe = self._maya_inst.executable if self._maya_inst else None
            b_exe = self._blender_inst.executable if self._blender_inst else None
            self._dcc_hdr.set_app_icons(m_exe, b_exe)
        except Exception as _e:
            _swallow(_e, "ui/main_window.py:1333 _locate_blender")
        self.statusBar().showMessage(tr("Blender: %s", "Blender: %s") % path)

    def _install_blender_bridge(self):
        vers = [i.version for i in getattr(self, "_blender_installs", []) if i.version != "?"]
        dirs = _bl.startup_dirs(vers)
        if not dirs:
            QMessageBox.warning(self, "Blender",
                                tr("Blender の設定フォルダが見つかりません。",
                                   "Blender config folder not found."))
            return
        msg = tr(
            "全ての Blender が起動時に連携ポートを自動で開くように、\n"
            "以下へ mfm_bridge.py を配置します:\n%s\n\n"
            "これにより、マネージャー以外から起動した Blender も\n"
            "「接続:」リストに表示されます（次回の Blender 起動から有効）。\n\n実行しますか？",
            "Places mfm_bridge.py in the folders below so every Blender opens a\n"
            "bridge port at startup:\n%s\n\nBlenders launched outside this manager "
            "will then appear in the Connect list (from the next launch).\n\nProceed?"
        ) % "\n".join(str(d) for d in dirs)
        if QMessageBox.question(self, tr("Blender連携のインストール", "Install Blender Bridge"),
                                msg, QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            written = _bl.install_startup(vers)
            QMessageBox.information(self, tr("完了", "Done"),
                                    tr("インストールしました:\n%s", "Installed:\n%s")
                                    % "\n".join(written))
        except Exception as e:
            QMessageBox.critical(self, tr("インストール失敗", "Install Failed"), str(e))

    # ---- 形式に応じた送り先の振り分け（r65） ----------------------------------
    # .blend → Blender / .ma .mb → Maya / 共通形式 → 選択中の DCC。
    # app を明示された時（D&D の落下先ウィンドウ）はそれを優先する。

    def _can_take_over_drop(self, paths, app: str, pid=None):
        """DCC のウィンドウへの落下を «Manager がブリッジ経由で» 処理するか（r90）。

        True の時、DCC には空のファイル一覧が渡り、DCC 自身のドロップ処理は
        走らない。Windows の D&D は落とし先の処理が終わるまでドラッグ元を
        止めるため、DCC が落としたスクリプトを同期実行してダイアログを出すと
        Manager が固まる（install.py で 250 秒以上停止した実例）。
        ブリッジに繋がっていない／扱えない形式なら False（従来どおり DCC に任せる）。
        ※ Windows の COM 呼び出しの中で呼ばれるので、重い処理は禁止。"""
        # r91: 戻り値は «Manager が引き受けるファイルの一覧»（空＝引き受けない）。
        # 各ファイルは «実行するコマンドの対象か» で判定する（.py に «開く» を
        # 送らない）。引き受けないファイルは DCC に実ファイルとして渡る。
        from core import dcc_caps
        if self._inside_maya or not paths:
            return []
        bridge = self._bl_bridge if app == "blender" else self._bridge
        if pid:                                   # 落とした窓の相手（ヘッダの接続先ではない）
            ports = _dt.ports_of(pid, app)
            if not ports:
                return []
            bridge = _to_dcc(app, ports[0], _dt.who_of(pid))
        try:
            asks = pid == 0 and bool(_dt.running(app))      # 窓が分からない。送る時に聞く
            if not asks and not bridge.is_connected(timeout=0.2):
                return []
        except Exception:
            return []
        action = self._sm.get("dnd_action", "open")
        taken = []
        for p in paths:
            if app == "maya" and dcc_caps.supports("maya", "run_script", p):
                taken.append(p)               # スクリプトは Maya と同じく実行
            elif action != "none" and dcc_caps.supports(app, action, p):
                taken.append(p)
        return taken

    def _maya_run_script(self, path: str):
        """Maya へ落とした .py / .mel を «Maya と同じ作法で» 実行する（r90）。
        .py は Maya 標準の executeDroppedPythonFile（onMayaDroppedPythonFile を
        呼ぶ）を使い、無い版では同等の処理をする。.mel は source。
        インストーラがダイアログを出しても Manager は待たない（非同期送信）。
        ダイアログが裏に隠れないよう、送信後に Maya を前面に出す。"""
        # r123: 共通ガードへ寄せる（進行中は受けない／完了後に窓を押し直す）
        if not self._dcc_guarded("run_script", path, "maya",
                                 lambda: self._maya_run_script_now(path)):
            return

    def _maya_run_script_now(self, path: str):
        p = escape_path(path)
        if os.path.splitext(path)[1].lower() == ".mel":
            inner = ("import maya.mel as _mel\n"
                     "_mel.eval('source \"%s\"')\n" % p)
        else:
            inner = (
                "import os, sys, runpy\n"
                "_p = '%s'\n"
                "_d = os.path.dirname(_p)\n"
                "try:\n"
                "    import maya.app.general.executeDroppedPythonFile as _edp\n"
                "    _edp.executeDroppedPythonFile(_p, '')\n"
                "except ImportError:\n"
                "    if _d not in sys.path:\n"
                "        sys.path.insert(0, _d)\n"
                "    _g = runpy.run_path(_p, run_name='__mfm_dropped__')\n"
                "    _f = _g.get('onMayaDroppedPythonFile')\n"
                "    if callable(_f):\n"
                "        _f('')\n" % p)
        inner = ("try:\n" + "".join("    " + l + "\n" for l in inner.splitlines())
                 + "except Exception as _e:\n"
                 "    _mfm_result = 'Failed: ' + str(_e)\n")
        code = "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % inner
        if self._maya_send_or_prompt(
                code, tr("スクリプト実行 %s", "Run script %s") % Path(path).name,
                log=(tr("スクリプト実行", "Run script"), path)):
            QTimer.singleShot(400, self._focus_connected_maya)

    def _dcc_once(self, kind: str, path: str, app: str) -> bool:
        """DCC へ送ってよいかの判定（r145 で «時間窓» を撤去）。

        ここで見るのは «今まさに進行中かどうか» という状態だけ:
        * ダイアログを出している最中（_dcc_in_progress）は新しい操作を受けない。
        * シーンを開く等の «後戻りできない» 種別は、前の送信が片付くまで
          受け付けない（開いている最中に次を送ると Maya ごと固まるため）。

        «同じ操作が短時間に 2 回来たら捨てる» という類の栓は持たない。
        ユーザーが 2 回やったら 2 回実行されるのが正しく、1 操作が 2 回
        届く問題は操作 ID による冪等化（core/dcc_log の _OPID）で潰す。"""
        import time as _time_mod
        from ui.browser_panel import _mfm_log
        try:
            key = (kind, os.path.normcase(os.path.abspath(path)), app or "")
        except Exception:
            key = (kind, path, app or "")
        now = _time_mod.monotonic()

        if kind in DESTRUCTIVE_KINDS:
            # r146（ユーザー報告 2026-11-16）: «実行中» の印を 1 つしか持って
            # いなかったので、ある Maya でシーンを開いている最中は、**別の
            # Maya** へも «開く» を送れなかった。止める理由（読み込み中の
            # Maya に次を送ると Maya ごと固まる）は送り先ごとの話なので、
            # 印も送り先（ポート）ごとに持つ。
            port = _dcc_target_port(self, app)
            pend = _dcc_pending_for(self, port)
            ctl = getattr(self, "_standby", None)
            if pend is not None and kind == "open" and ctl is not None and ctl.usable():
                pend = None            # 待機中の別の Maya で開くので、待たせない
            if pend is not None:
                pend_key, pend_t = pend
                _mfm_log("dcc-send: 実行中のため抑止 kind=%s app=%s port=%s dt=%.1f "
                         "pending=%r path=%r"
                         % (kind, app, port, now - pend_t, pend_key, path))
                self.statusBar().showMessage(
                    tr("前の「%s」がまだ終わっていないため送りませんでした"
                       "（Maya 側の確認ダイアログを確認してください。"
                       "別の接続先へは送れます）",
                       "Not sent: the previous \u201c%s\u201d has not finished "
                       "(check for a confirmation dialog in Maya; "
                       "other connections still accept it)")
                    % Path(pend_key[1]).name, 10000)
                # r120: 抑止したら «本当にまだ終わっていないのか» をその場で
                # 確かめる。終わっていれば印が落ち、次の操作はすぐ通る。
                self._start_dcc_watch()
                QTimer.singleShot(0, self._poll_dcc_idle)
                return False
            # ここでは «予約» するだけ。実際に DCC へ送る瞬間
            # （_bridge_send_async）で «実行中» に昇格させる。
            # こうしないと、Maya 内実行や途中で止めた経路で印が残り続け、
            # 以後 2 分間 «開く» が効かなくなる。
            self._dcc_arm = (key, kind)

        # r123: **ダイアログを出している最中は新しい操作を一切受け付けない。**
        # 時間窓だけでは守れない: リファレンスは Namespace の «モーダル»
        # ダイアログを出すので、ユーザーが入力している間に 1.2 秒窓が
        # 過ぎてしまう。その後に «溜まっていた 2 回目» が配送されると
        # 窓をすり抜けて 2 回実行される（実機 2026-10-06）。
        # 種別を問わず «操作が 1 つ進行中なら次は受けない» にする。
        busy = getattr(self, "_dcc_in_progress", None)
        if busy is not None:
            _mfm_log("dcc-send: 進行中のため抑止 kind=%s path=%r busy=%r"
                     % (kind, path, busy))
            self._dcc_arm = None
            return False

        # r145: «1.2 秒以内の同じ操作は捨てる» という時間窓は撤去した。
        # ユーザーが続けて 2 回実行したら 2 回実行されるのが正しい。
        # 1 操作が 2 回届いてしまう問題は、操作 ID による冪等化
        # （core/dcc_log の _OPID）で «実行側» が保証する。
        return True

    # ── r120: «前の操作が終わったか» の見張り ───────────────────────────
    # 「開く」は応答を待たない（読み込みに数十秒かかる）。そのため
    # «実行中» の印を落とす機会が無く、一度 Maya で開くと以後ずっと
    # 「前の〜がまだ終わっていない」で送れなくなっていた。
    # DCC が «また応答するようになった» ＝ 前の操作は終わっている、を
    # 軽い問い合わせで確かめて落とす。
    DCC_WATCH_MS = 1500

    def _start_dcc_watch(self):
        try:
            t = getattr(self, "_dcc_watch_timer", None)
            if t is None:
                t = QTimer(self)
                t.setInterval(self.DCC_WATCH_MS)
                t.timeout.connect(self._poll_dcc_idle)
                self._dcc_watch_timer = t
            t.start()
        except Exception as _e:
            # 見張りは «あれば助かる» もの。作れなくても本筋は止めない。
            _swallow(_e, "ui/main_window_dcc.py _start_dcc_watch")

    def _stop_dcc_watch(self):
        t = getattr(self, "_dcc_watch_timer", None)
        if t is not None:
            t.stop()

    # ── r146（2026-11-16）: «実行中» の印は送り先（ポート）ごとに持つ ───────────────
    # 印の出し入れはモジュール関数（_dcc_pend_map ほか。ファイル末尾）。
    def _dcc_pend_map(self) -> dict:
        return _dcc_pend_map(self)

    @staticmethod
    def _dcc_port_of(bridge):
        return _dcc_port_of(bridge)

    def _dcc_promote_arm(self, bridge):
        """予約（_dcc_arm）を «実行中» に昇格させる。実際に DCC へ渡す所
        （_bridge_send_async）から呼ぶ。"""
        import time as _t
        arm = getattr(self, "_dcc_arm", None)
        if not arm:
            return
        self._dcc_arm = None
        self._dcc_pend_map()[self._dcc_port_of(bridge)] = (arm[0], _t.monotonic())
        self._start_dcc_watch()

    def _on_dcc_sent_done(self, port: int, ok: bool, has_reply: bool):
        """送信の結果（UIスレッド）。応答が返った／送れなかった時だけ、
        **その送り先の** 印を落とす（応答なし＝まだ処理中、は落とさない）。"""
        # r150: 直後に届く done（同じスレッドから出した順に届く）が «どの送り先の
        # 応答か» を知るために覚えておく（開いた Maya へ «解除する» を送り返す）。
        self._last_done_port = int(port or 0)
        if (not ok) or has_reply:
            self._clear_dcc_pending(port=(int(port) or None))

    def _poll_dcc_idle(self):
        import threading
        import time as _t
        m = self._dcc_pend_map()
        now = _t.monotonic()
        for port in list(m):
            # 最後の歯止め。ここまで応答が無いなら印は害でしかない。
            # ポートが分からない印は見張りようが無いので落とす（従来どおり）。
            if (not port) or (now - m[port][1]) >= DESTRUCTIVE_HOLD_SEC:
                self._clear_dcc_pending(port=port)
        if not m:
            self._stop_dcc_watch()
            return
        busy = self.__dict__.setdefault("_dcc_watch_busy_ports", set())
        backoff = self.__dict__.setdefault("_dcc_watch_backoff", {})
        for port, (pend_key, _t0) in list(m.items()):
            if port in busy:
                continue
            # r146: 応答が無かった直後は間を空ける。1.5 秒ごとに繋ぎに行くと、
            # 読み込み中で accept が止まっている Maya の待ち行列（backlog）を
            # こちらが埋めてしまい、スキャンまで «接続 timed out» になって
            # 一覧から消える（実機 2026-10-20 15:40）。
            if now < backoff.get(port, 0.0):
                continue
            busy.add(port)
            app = (pend_key[2] or "maya") if len(pend_key) > 2 else "maya"

            def _run(p=port, a=app):
                idle = False
                try:
                    if a == "blender":
                        br, code = _bl.BlenderBridge(p), _bl.IDENTIFY_CODE
                    else:
                        br, code = MayaBridge(p), IDENTIFY_CODE
                    ok, reply = br.send_python(code, timeout=1.0)
                    idle = bool(ok and parse_identify(reply))
                except Exception:
                    idle = False
                self._bridge_notify.dcc_idle.emit(int(p), idle)

            threading.Thread(target=_run, daemon=True,
                             name="mfm-dcc-idle-watch").start()

    DCC_WATCH_BACKOFF_SEC = 8.0     # 応答が無かった後、次に聞くまでの間

    def _on_dcc_idle(self, port: int, idle: bool):
        """見張りの結果（UIスレッド）。応答があれば «実行中» を解除する。"""
        import time as _t
        port = int(port)
        self.__dict__.setdefault("_dcc_watch_busy_ports", set()).discard(port)
        backoff = self.__dict__.setdefault("_dcc_watch_backoff", {})
        if not idle:
            backoff[port] = _t.monotonic() + self.DCC_WATCH_BACKOFF_SEC
            return
        backoff.pop(port, None)
        m = self._dcc_pend_map()
        hit = m.get(port)
        if hit is None:
            if not m:
                self._stop_dcc_watch()
            return
        pend_key = hit[0]
        self._clear_dcc_pending(port=port)
        try:
            from ui.browser_panel import _mfm_log
            _mfm_log("dcc-send: 実行中の印を解除（DCC が応答した） port=%s pending=%r"
                     % (port, pend_key))
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _on_dcc_idle(log)")
        self.statusBar().showMessage(
            tr("「%s」が終わりました。次の操作を送れます。",
               "\u201c%s\u201d finished. You can send the next action.")
            % Path(pend_key[1]).name, 4000)

    _DCC_ALL_PORTS = object()

    def _clear_dcc_pending(self, kind=None, port=_DCC_ALL_PORTS):
        """«実行中» の印を落とす。応答が返った時／送信できなかった時に呼ぶ。
        port を渡せばその送り先の分だけ、渡さなければ全部（r146（2026-11-16））。"""
        if kind is not None and kind not in DESTRUCTIVE_KINDS:
            return
        m = self._dcc_pend_map()
        if port is self._DCC_ALL_PORTS:
            m.clear()
            self._dcc_arm = None
        else:
            m.pop(port, None)
            self.__dict__.setdefault("_dcc_watch_busy_ports", set()).discard(port)
            self.__dict__.setdefault("_dcc_watch_backoff", {}).pop(port, None)
        if not m:
            self._stop_dcc_watch()

    def _dcc_accepts(self, command: str, path: str, app: str) -> bool:
        """«そのコマンドの対象か» の関所（r91、ユーザー指示: 対象外には絶対に
        反応しない）。対象外ならステータスに理由を出して False。"""
        from core import dcc_caps
        from ui.browser_panel import _mfm_log
        if dcc_caps.supports(app, command, path):
            return True
        name = "Blender" if app == "blender" else "Maya"
        msg = tr("スキップ: %s は %s の「%s」の対象外です",
                 "Skipped: %s is not a target of %s \"%s\"") % (
            Path(path).name, name, dcc_caps.command_label(command))
        _mfm_log("dcc-gate: " + msg)
        try:
            self.statusBar().showMessage(msg, 6000)
        except Exception as _e:
            _swallow(_e, "ui/main_window.py:1478 _dcc_accepts")
        return False

    # ── r123: DCC へ送る操作は «すべて» ここを通す ─────────────────────
    # 入口ごとにガードを書くと必ず書き忘れが出る（実際、シーン保存／選択の
    # 書き出しにはガードが無かった）。1 本の関数に集約し、
    #   * 進行中は次を受けない（ダイアログ表示中を含む）
    #   * 1 操作につき 1 個の操作 ID を発行する（r145）
    # を必ず通す。
    def _dcc_guarded(self, kind: str, path: str, app: str, fn):
        # r145: 二重実行の調査用。«どの経路から・どのウィンドウ実体が» 呼んだかを
        # 必ず残す（実機 2026-10-08: リファレンス／インポートが 2 回実行された）。
        try:
            import traceback as _tb
            from ui.browser_panel import _mfm_log
            trail = " < ".join(
                "%s:%d %s" % (os.path.basename(fr.filename), fr.lineno, fr.name)
                for fr in list(reversed(_tb.extract_stack()[:-1]))[:8])
            _mfm_log("dcc-call: kind=%s app=%s win=%#x path=%r\n"
                     "          trail: %s" % (kind, app, id(self), path, trail))
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _dcc_guarded(log)")
        if not self._dcc_accepts(kind, path, app):
            return False
        if not self._dcc_once(kind, path, app):
            return False
        self._dcc_begin_op(kind, path, app)
        try:
            fn()
        finally:
            self._dcc_end_op()
        return True

    # ── 1 操作の始まりと終わり（r145 で 1 箇所に集約）──────────────────
    def _dcc_begin_op(self, kind: str, path: str, app: str):
        """操作の開始を記録し、この操作の ID を発行する。

        ID は «1 操作 = 1 個»。送信経路が何本に枝分かれしても同じ ID を持ち、
        DCC 側は同じ ID を 2 回実行しない（core/dcc_log の _OPID）。"""
        from core.dcc_log import new_op_id
        try:
            key = (kind, os.path.normcase(os.path.abspath(path)), app or "")
        except Exception:
            key = (kind, path, app or "")
        self._dcc_in_progress = key
        self._dcc_op_id = new_op_id()
        try:
            from ui.browser_panel import _mfm_log
            _mfm_log("dcc-op: opid=%s kind=%s app=%s path=%r"
                     % (self._dcc_op_id[:8], kind, app, path))
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _dcc_begin_op(log)")
        return key

    def _dcc_end_op(self):
        self._dcc_op_id = ""
        self._dcc_in_progress = None

    def _dcc_open(self, path: str, app: str = None):
        target = app or dcc_for_path(path, self._dcc)
        if target != "blender":
            # r158: この PC に無いプラグインの記述があれば、開く前に聞く
            return _stale_or_go(self, path, "open", lambda: self._dcc_guarded(
                "open", path, target, lambda: self._maya_open(path)))
        self._dcc_guarded("open", path, target, lambda: self._blender_open(path))

    def _dcc_import(self, path: str, app: str = None):
        target = app or dcc_for_path(path, self._dcc)
        if target != "blender":
            return _stale_or_go(self, path, "import", lambda: self._dcc_guarded(
                "import", path, target, lambda: self._maya_import(path)))
        self._dcc_guarded("import", path, target, lambda: self._blender_import(path))

    def _dcc_reference(self, path: str, app: str = None, ask_ns: bool = True):
        target = app or dcc_for_path(path, self._dcc)
        if target != "blender":
            return _stale_or_go(self, path, "reference", lambda: self._dcc_guarded(
                "reference", path, target, lambda: self._maya_reference(path, ask_ns=ask_ns)))
        self._dcc_guarded("reference", path, target, lambda: self._blender_link(path))

    # ── この PC に無いプラグインの記述（r158、ユーザー指示 2026-12-02）──────────
    STALE_CHECK_KEY = "stale_plugin_check"
    # 点検の上限（実機 2026-12-11: 終わらない点検で開けなくなった）。上限を過ぎたら点検せずに開く。
    # «スキップ»«キャンセル» は少し待ってから出す（すぐ終わる点検では出さない）。
    STALE_CHECK_TIMEOUT_MS = 15000
    STALE_CHECK_EXIT_MS = 2000


    def _maya_answers(self) -> bool:
        """今の接続先に «使えるプラグイン» を聞けるか（起動の途中・別のファイルを開いている途中は不可）。"""
        ctl = self._standby
        return not (ctl.on() and ctl.busy_here()) and self._bridge.is_connected(timeout=0.3)

    def _later_gate(self, log):
        """これから送る操作のうち、開く直前に点検する物なら (パス, 種別)。済み・対象外は None。

        点検は «使えるプラグイン» を相手の Maya に聞く。Maya を起動してから開く時は、起動した
        Maya に聞いてから、いつもと同じ点検と確認をして送る。"""
        op = getattr(self, "_dcc_in_progress", None)
        if not op or not log or getattr(self, "_gate_passed", False) or getattr(self, "_sm", None) is None:
            return None
        if op[0] not in ("open", "import", "reference") or not self._sm.get(self.STALE_CHECK_KEY, False):
            return None
        return (log[1], op[0]) if str(log[1]).lower().endswith((".ma", ".mb")) else None

    def _over_maya(self, dlg):
        """起動した Maya が前に出ている時の点検の窓。後ろに隠れて «固まった» に見えないよう手前に出す。"""
        if getattr(self, "_stale_late", False):
            dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        return dlg

    def _maya_avail_plugins(self, cached_only=False, port=None, timeout=2.0):
        """接続中の Maya で使えるプラグイン名（小文字の集合）。Maya ごとに 1 回だけ
        聞いて覚える（開くたびに探さない）。聞けなければ None（点検しない）。
        cached_only=True なら Maya に聞かない（覚えていなければ None）。"""
        from core import stale_plugins as sp
        cache = self.__dict__.setdefault("_avail_plugins", {})
        if self._inside_maya:
            if "self" not in cache:
                try:
                    cache["self"] = sp.parse_avail(eval(sp.AVAIL_CODE))
                except Exception:
                    return None
            return cache["self"]
        port = port or getattr(getattr(self, "_bridge", None), "port", None)
        if not port:
            return None
        who = _dt.owner(port)
        key = (int(port), who[0] if who else None)
        if key in cache:
            return cache[key]
        if cached_only:
            return None
        try:
            ok, rep = _to_maya(port, who).send_python(sp.AVAIL_CODE, timeout=timeout)
        except Exception:
            return None
        got = sp.parse_avail(rep) if ok else None
        if got:
            cache[key] = got
        return got

    def _prefetch_avail(self, port, pid):
        """Maya につながった時に、使えるプラグインの一覧を 1 回だけ取って覚える
        （スキャンのスレッドから呼ばれる。開く時に待たせないため）。"""
        from core import stale_plugins as sp
        try:
            cache = self.__dict__.setdefault("_avail_plugins", {})
            key = (int(port), pid)
            if key in cache:
                return
            ok, rep = _to_maya(port, _dt.who_of(pid)).send_python(sp.AVAIL_CODE, timeout=2.0)
            got = sp.parse_avail(rep) if ok else None
            if got:
                cache[key] = got
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _prefetch_avail")

    # ── Maya のツールで増える右クリック・ユーザーの右クリック（2026-12-16）──────────
    def _tools_key(self, port):
        return (int(port), (getattr(self, "_conn_pids", {}) or {}).get(port))

    def _prefetch_tools(self, port, pid=None):
        """その Maya に入っているツールの機能を 1 回だけ調べて覚える（core/dcc_tool_actions）。
        スキャンのスレッドから呼ぶ（右クリックの時に待たせないため）。"""
        from core import dcc_tool_actions as dta
        try:
            cache = self.__dict__.setdefault("_tool_avail", {})
            key = (int(port), pid)
            if key in cache:
                return
            ok, rep = _to_maya(port, _dt.who_of(pid)).send_python(dta.probe_code(), timeout=3.0, tag="tool-probe")
            got = dta.parse_probe(rep) if ok else None
            if got is not None:
                cache[key] = got
                from ui.browser_panel import _mfm_log
                _mfm_log("tool-probe port=%s pid=%s %s" % (port, pid, got))
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _prefetch_tools")

    def _context_menu_extras(self, paths):
        """右クリックの追加項目（ブラウザの右クリックから呼ばれる。待たない）。"""
        from core import dcc_tool_actions as dta, user_menus as um
        out = {"tools": [], "user": []}
        bridge = self._connected_maya_bridge() if hasattr(self, "_connected_maya_bridge") else None
        port = getattr(bridge, "port", None) if bridge is not None else None
        if port:
            key = self._tools_key(port)
            avail = (self.__dict__.get("_tool_avail") or {}).get(key)
            if avail is None:
                import threading
                threading.Thread(target=self._prefetch_tools, args=key, daemon=True,
                                 name="mfm-tool-probe").start()
            for a in dta.matching(paths, avail or {}):
                label = "%s: %s" % (a["tool"], tr(*a["label"]))
                out["tools"].append((label, (lambda a=a, ps=list(paths), lb=label: self._run_tool_action(a, ps, lb)),
                                     tr("接続中の Maya で実行", "Runs in the connected Maya")))
        for it in um.matching(um.load(self._sm), paths):
            tip = "Maya" if it["target"] == "maya" else "Manager"
            out["user"].append((it["name"], (lambda it=it, ps=list(paths): self._run_user_menu(it, ps)), tip))
        return out

    def _run_tool_action(self, action, paths, label):
        cf = action.get("confirm")
        if cf and paths:
            from core.i18n import tr as _tr
            if QMessageBox.question(self, label, _tr(cf[0], cf[1]) % Path(paths[0]).name,
                                    QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
                return
        self._send_tool_action(action, paths, label)

    def _send_tool_action(self, action, paths, label):
        from core import dcc_tool_actions as dta
        if action.get("writes") and paths:
            # r163: 選んだファイルを書き換える道具は、保存と同じチェックアウトの確認を通す
            from core import save_target_guard as _sg
            if _sg.needs_fix(paths[0]):
                self._ask_readonly_then(
                    paths[0], lambda: self._send_tool_action(action, paths, label))
                return
        if self._maya_send_or_prompt(dta.run_code(action, paths), label, log=(label, paths[0])):
            QTimer.singleShot(400, self._focus_connected_maya)

    def _run_user_menu(self, item, paths):
        from core import user_menus as um
        name = item.get("name", "")
        if item.get("target") == "manager":
            err = um.run_local(item, paths)
            if err:
                QMessageBox.warning(self, name, err)
            else:
                self.statusBar().showMessage(tr("実行しました: %s", "Ran: %s") % name, 5000)
            return
        self._maya_send_or_prompt(um.maya_code(item, paths), name, log=(name, paths[0]))

    def _stale_gate(self, path, kind, go, port=None, avail=None):
        """開く・インポート・リファレンスの前の点検。問題が無ければそのまま go()。

        port: 起動したばかりの Maya へ送る時のポート。avail: その Maya が答えた一覧（聞いてあれば）。"""
        self._stale_late = late = port is not None
        given = avail
        low = str(path).lower()
        # 既定 OFF（ユーザー指示 2026-12-05: ヘッダの «シーンクリーンアップ» で ON にした時だけ）
        if not low.endswith((".ma", ".mb")) or not self._sm.get(self.STALE_CHECK_KEY, False):
            return go()
        # 使えるプラグインの一覧は Maya ごとに 1 回だけ聞いて覚える。まだ覚えていない
        # 時（起動直後の最初の 1 回）だけ、裏で聞いてから点検する（最大 2 秒。Maya が
        # 応答しなければ点検せずに開く）。2 回目からは聞かずに点検する。
        # r158 実機（2026-12-02）: 最初の 1 回を «点検せずに開く» にしていたため、
        # 起動直後に開いたエラーのシーンで一覧が出なかった。
        def _work():
            try:
                avail = given or (self._maya_avail_plugins(port=port, timeout=10.0) if late
                                  else self._maya_avail_plugins())
            except Exception:
                avail = None
            from core import scene_cleanup as sc
            return sc.check(path, avail) if avail is not None else None
        # 点検の間も «Manager が何かしている» ことを必ず見せる（ユーザー指示 2026-12-05:
        # «コンパクトになった後、何のリアクションもないまま何も起きないのはバグに見える»）
        busy = None
        try:
            from ui.stale_plugin_dialog import StaleBusyDialog
            busy = self._over_maya(StaleBusyDialog(path, parent=self))
            busy.show()
            busy.raise_()
            from core.compat import QApplication as _QA
            _QA.processEvents()      # 白いまま出ないよう、先に描かせてから点検を始める（実機 2026-12-06）
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _stale_gate(busy)")
        self.statusBar().showMessage(tr("シーンを点検しています: %s", "Checking the scene: %s")
                                     % Path(path).name)

        # 点検は必ず終わらせる（実機 2026-12-11: 参照の多い大きなシーンで «点検しています» が出たまま
        # 終わらなかった）。時間切れ・«スキップ»・«キャンセル» のどれかが先に来たら、
        # 遅れて届いた点検の結果は捨てる。決着は 1 回だけ。
        state = {"settled": False}

        def _close_busy():
            if busy is not None:
                try:
                    busy.finish()
                except Exception as _e:
                    _swallow(_e, "ui/main_window_dcc.py _stale_gate(busy close)")

        def _settle(why):
            if state["settled"]:
                return False
            state["settled"] = True
            _close_busy()
            # 2026-12-17（ユーザー報告: 点検の窓が出たまま）: 閉じられなかった時の最後の砦
            if busy is not None:
                QTimer.singleShot(600, lambda: _force_hide(busy))
            if why != "done":
                from core import scene_cleanup as _sc
                _sc.clog("点検を打ち切り（%s）: %s" % (why, path))
            return True

        def _done(info):
            if not _settle("done"):
                return                      # もう時間切れ等で開いた（またはやめた）
            self._stale_after_check(path, kind, go, info, port)

        def _skip():
            if _settle("スキップ"):
                self.statusBar().showMessage(tr("点検をやめて開きます: %s", "Skipped the check: %s")
                                             % Path(path).name)
                go()

        def _cancel():
            if _settle("キャンセル"):
                self.statusBar().showMessage(tr("開くのをやめました: %s", "Cancelled: %s")
                                             % Path(path).name)

        def _timeout():
            if _settle("%d 秒で終わらず" % (self.STALE_CHECK_TIMEOUT_MS // 1000)):
                self.statusBar().showMessage(
                    tr("点検が %d 秒で終わらなかったため、点検せずに開きます: %s",
                       "The check did not finish in %d s; opening without it: %s")
                    % (self.STALE_CHECK_TIMEOUT_MS // 1000, Path(path).name))
                go()

        if busy is not None:
            try:
                busy.offer_exit(_skip, _cancel, after_ms=self.STALE_CHECK_EXIT_MS)
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _stale_gate(offer_exit)")
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(_timeout)
        t.start(int(self.STALE_CHECK_TIMEOUT_MS))
        state["timer"] = t
        self._run_bg(_work, _done)
        return None

    def _stale_after_check(self, path, kind, go, info, port=None):
        if not isinstance(info, dict):        # 問題なし／点検できなかった
            return go()
        from ui.stale_plugin_dialog import StalePluginDialog, RUN, SKIP
        preset = self._stale_preset_name()
        rules = self._sm.get_stale_rules(preset) if hasattr(self._sm, "get_stale_rules") else {}
        from core import scene_cleanup as _sc
        if not _sc.needs_dialog(info, rules):
            # 2026-12-18（ユーザー指示）: 決めること・やることが無ければ窓を出さずにそのまま開く
            _sc.clog("問題なし（登録どおり残す・情報だけ）: 窓を出さずに開く %s" % path)
            return go()
        d = self._over_maya(StalePluginDialog(info, kind, parent=self, rules=rules, preset=preset))
        # モーダルのまま: 答えが出るまで «開く» を送れない（開いた後では消しても
        # Maya のエラーは出てしまう）。
        d.exec()
        if d.choice not in (RUN, SKIP):
            self.statusBar().showMessage(tr("キャンセルしました: %s", "Cancelled: %s")
                                         % Path(path).name)
            return None
        self._stale_maybe_register(d, preset, rules)
        if d.choice == SKIP:
            return go()
        self._stale_top = path
        plan = list(d.plan_ops())
        # 2026-12-17（ユーザー報告: 実行しても消えないまま開く）: ファイルの記述を消しても、
        # そのプラグインの «不明なノード» が残っていると Maya は開いた後も要求を戻す。
        # 開いた後に Maya の中でも、選んだプラグインの要求と不明なノードを外す（未保存のまま）。
        names = []
        for f_, ops_ in plan:
            names += list((ops_ or {}).get("plugins") or []) if isinstance(ops_, dict) else list(ops_ or [])
        names = sorted(set(names))

        def _go_then_clean():
            r = go()
            if names and kind == "open":
                self._stale_post_open(names, port)
            return r
        return self._stale_apply(plan, _go_then_clean)

    def _stale_post_open(self, names, port=None):
        """開いたシーンから、選んだプラグインの要求と、そのプラグインの不明なノードを外す。
        «開く» の後に同じ Maya へ送る（commandPort は届いた順に実行するので、開き終わってから走る）。"""
        from core import scene_cleanup as sc
        code = sc.post_open_code(names)
        if self._inside_maya:
            QTimer.singleShot(0, lambda: eval(code, {}))
            return
        # 起動したばかりの Maya へ開いた時は、その Maya へ（今の接続先は変わっていることがある）
        import copy
        br = _to_maya(port, _dt.owner(port)) if port else copy.copy(getattr(self, "_bridge", None))
        if br is None:
            return
        import threading
        import time as _t

        def _run():
            _t.sleep(0.8)            # «開く» が先に届くように
            try:
                ok, rep = br.send_python(code, timeout=900.0, tag="stale-post-open")
                sc.clog("開いた後の片付け: ok=%s %s" % (ok, str(rep)[:200]))
            except Exception as e:
                sc.clog("開いた後の片付け: 失敗 %r" % (e,))
        threading.Thread(target=_run, daemon=True, name="mfm-stale-post").start()

    def _ask_register_stale(self, preset, rows):
        """rows = [(名前, これまで(None/True/False), 今回(bool))]。保存するなら True。"""
        from ui.stale_plugin_dialog import StaleRegisterDialog
        d = self._over_maya(StaleRegisterDialog(preset, rows, parent=self))
        # モーダルのまま: 答え（保存するか）が決まってから書き換えに進む
        return d.exec() == QDialog.Accepted

    def _stale_preset_name(self):
        """操作したエリアのプリセット名（無ければ最後に使ったプリセット）。"""
        try:
            b = self._active_browser() if hasattr(self, "_active_browser") else None
            for a in getattr(self, "_areas", []) or []:
                if a.browser is b and getattr(a, "quick_nav", None) is not None:
                    name = getattr(a.quick_nav, "_active", "")
                    if name:
                        return name
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _stale_preset_name")
        return self._sm.get("quick_nav_preset", "default") or "default"

    def _stale_maybe_register(self, dlg, preset, rules):
        """未登録のプラグインがあれば登録するか、登録と違う選択なら更新するかを聞く。"""
        new, changed = dlg.registration()
        if not hasattr(self._sm, "save_stale_rules"):
            return
        from core import cleanup_rules as cr
        low = {k.lower(): v for k, v in (rules or {}).items()}
        rows = [(n, None, bool(v)) for n, v in new.items()]
        rows += [(n, bool((low.get(n.lower()) or {}).get("remove")), bool(v)) for n, v in changed.items()]
        cnew, cchanged = dlg.registration_cleanup() if hasattr(dlg, "registration_cleanup") else ({}, {})
        saved = cr.cleanup_rules(rules)
        rows += [(cr.item_title(k), None, v, k) for k, v in cnew.items()]
        rows += [(cr.item_title(k), saved.get(k), v, k) for k, v in cchanged.items()]
        if not rows:
            return
        if not self._ask_register_stale(preset, rows):
            return
        out = dict(rules or {})
        for n, v in list(new.items()) + list(changed.items()):
            out[n.lower()] = {"name": n, "remove": bool(v)}
        cl = dict(saved)
        cl.update(cnew)
        cl.update(cchanged)
        out = cr.with_cleanup(out, cl)
        self._sm.save_stale_rules(preset, out)
        self.statusBar().showMessage(tr("今回の判別をプリセット «%s» に保存しました",
                                        "Saved the choices to preset \"%s\"") % preset)

    def _stale_apply(self, plan, go):
        """plan = [(ファイル, [プラグイン名])]（参照先が先、開くファイルが最後）を直してから go()。

        ユーザー指示 2026-12-02: «何の反応もない状態で処理するのは最悪。参照先を先に
        動かし、その進捗は必ず表示し続ける（何ファイル中の何ファイル目か）。Maya で
        開くのは確定なので Maya を止めて表示してよい»。
          1. 読み取り専用のファイルは先にチェックアウト等を聞く（断ったファイルは直さない）
          2. 書き換えは 1 本のスレッドで順に。Manager に進み具合の窓、Maya にも
             progressWindow を出し続ける
          3. 終わったら窓を閉じて go()。失敗したファイルがあれば、開くかを聞く"""
        self._stale_writable(list(plan), [], go)

    def _stale_writable(self, todo, ok, go):
        if not todo:
            return self._stale_run_batch(ok, go)
        (fpath, names), rest = todo[0], todo[1:]
        from core import save_target_guard as _sg
        if _sg.needs_fix(fpath):
            self._ask_readonly_then(
                fpath, lambda: self._stale_writable(rest, ok + [(fpath, names)], go),
                note=tr("シーンクリーンアップのため、このファイルを書き換えます。",
                        "This file is rewritten for the scene cleanup."),
                declined=lambda: self._stale_writable(rest, ok, go))
            return None
        return self._stale_writable(rest, ok + [(fpath, names)], go)

    def _stale_maya_progress(self, op, n=0, i=0, status=""):
        """Maya 側の進み具合の窓（つながっている時だけ。失敗しても書き換えは続ける）。
        2026-12-17: «閉じる» は届くまで何度か送る（届かないと Maya に窓が残り続ける）。"""
        from ui.stale_plugin_dialog import maya_progress_code
        br = getattr(self, "_bridge", None)
        if br is None or getattr(self, "_inside_maya", False):
            return
        tries = 4 if op == "end" else 1
        for k in range(tries):
            try:
                ok, _rep = br.send_python(maya_progress_code(op, n, i, status),
                                          timeout=2.0 if op != "end" else 6.0, tag="stale-progress")
                if ok:
                    return
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py _stale_maya_progress")
            if k + 1 < tries:
                import time as _t
                _t.sleep(1.0)

    def _stale_run_batch(self, files, go):
        if not files:
            return go()
        import threading
        from core import scene_cleanup as sc
        from ui.stale_plugin_dialog import StaleProgressDialog, StalePump
        top = os.path.normcase(str(getattr(self, "_stale_top", "") or ""))
        n = len(files)
        dlg = self._over_maya(StaleProgressDialog(n, parent=self))
        pump = StalePump()
        self.__dict__.setdefault("_ui_calls", []).append(pump)

        def _on(msg):
            k = msg[0]
            if k == "file":
                dlg.on_file(msg[1], msg[2], msg[3], os.path.normcase(msg[3]) == top)
            elif k == "bytes":
                dlg.on_bytes(msg[1], msg[2])
            elif k == "done":
                dlg.finish()
                dlg.close()
                try:
                    self._ui_calls.remove(pump)
                except (ValueError, AttributeError):
                    pass
                self._stale_batch_done(msg[1], go)
        pump.sig.connect(_on)
        dlg.show()
        dlg.raise_()

        def _work():
            out = []
            try:
                self._stale_maya_progress("start", n, 0, tr("シーンクリーンアップ中…", "Scene cleanup…"))
                for i, (fpath, names) in enumerate(files, 1):
                    pump.sig.emit(("file", i, n, fpath))
                    label = (tr("開くファイル", "File to open") if os.path.normcase(fpath) == top
                             else tr("参照先", "Reference"))
                    self._stale_maya_progress("step", n, i - 1, "%s %d / %d: %s"
                                              % (label, i, n, os.path.basename(fpath)))
                    last = [-1]

                    def _prog(done_b, total_b, _l=last):
                        pct = int(100 * done_b / total_b) if total_b else 100
                        if pct != _l[0]:
                            _l[0] = pct
                            pump.sig.emit(("bytes", done_b, total_b))
                    try:
                        ops = names if isinstance(names, dict) else {"plugins": list(names)}
                        r = sc.apply(fpath, ops, progress=_prog)
                        out.append((fpath, sum(r.values()), None))
                    except Exception as e:
                        out.append((fpath, 0, str(e)))
            finally:
                self._stale_maya_progress("end")
                pump.sig.emit(("done", out))
        threading.Thread(target=_work, daemon=True, name="mfm-stale-rewrite").start()
        return None

    def _stale_batch_done(self, results, go):
        bad = [(p, err) for p, _c, err in results if err]
        okc = [(p, c) for p, c, err in results if not err]
        if okc:
            self.statusBar().showMessage(
                tr("シーンクリーンアップで直しました: %s", "Scene cleanup fixed: %s")
                % ", ".join("%s (%d)" % (Path(p).name, c) for p, c in okc))
        if bad:
            box = self._over_maya(QMessageBox(self))
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(tr("Maya File Manager — 消せなかったファイル",
                                  "Maya File Manager — Files not changed"))
            box.setText(tr("次のファイルは書き換えられませんでした。このまま開きますか？",
                           "These files could not be rewritten. Open anyway?"))
            box.setInformativeText("\n".join("%s\n  %s" % (p, e) for p, e in bad))
            yes = box.addButton(tr("開く", "Open"), QMessageBox.AcceptRole)
            box.addButton(tr("開かない", "Don't open"), QMessageBox.RejectRole)
            box.exec()      # モーダルのまま: 開くかどうかの答えを待つ
            if box.clickedButton() is not yes:
                return None
        return go()

    def _maya_send_or_prompt(self, code: str, label: str, log=None, opens=False) -> bool:
        """起動済みMaya（commandPort）へPythonコードを送る。未接続なら
        Mayaの起動を提案する。送信を開始できたら True。
        log=(操作名, パス) を渡すと Maya のスクリプトエディタにログを残す（r88）。

        r145: 包む時に «この操作の ID» を埋め込む。同じ ID が Maya に 2 回
        届いても実行は 1 回きり（配送の重複に強い）。ユーザーが続けて 2 回
        実行した時は ID が別なので、どちらも実行される。"""
        # opens = シーンを開く操作。裏起動がオンなら、待機中の Maya へ聞かずに開く。
        # 今の接続先が別のファイルを開いている途中の時は、そこへ送らない。
        if log:
            from core.dcc_log import wrap_maya, new_op_id
            code = wrap_maya(code, log[0], log[1],
                             op_id=getattr(self, "_dcc_op_id", "") or new_op_id())
        ctl = getattr(self, "_standby", None)
        ctl = ctl if ctl is not None and ctl.on() else None
        gate = self._later_gate(log)
        if ctl is not None and ctl.join(code, label, log, opens, gate):
            return True
        if not (ctl is not None and ctl.busy_here()) and self._bridge.is_connected(timeout=0.3):
            self.statusBar().showMessage(
                tr("Mayaへ送信中: %s …", "Sending to Maya: %s …") % label)
            self._bridge_send_async(code, label)
            return True
        if ctl is not None and opens and ctl.open(code, label, log, gate):
            return True
        arm, self._dcc_arm = getattr(self, "_dcc_arm", None), None    # 送れていないので «実行中» ではない
        op = {"app": "maya", "code": code, "label": label, "log": log, "gate": gate, "arm": arm, "opens": opens}
        # 選んだ Maya が読み込み中などで受けられない時は、別の Maya を勧めず、今までどおり起動を聞く
        busy = (ctl is not None and ctl.busy_here()) or (self._bridge.who and self._bridge.is_same())
        if busy or not self._ask_target(op):
            self._offer_launch(op)
        return False

    def _offer_launch(self, op):
        """動いている相手が無い時、起動するかを聞く。"""
        name, inst = self._dcc_label(op["app"]), self._blender_inst if op["app"] == "blender" else self._maya_inst
        ver = inst.version if inst else ""
        ret = QMessageBox.question(
            self, tr("%s 未接続", "%s Not Connected") % name,
            # r145: «マネージャーから起動した Maya だけ» は嘘になった
            # （userSetup の連携を入れてあれば普通に起動した Maya も拾う）。
            # 説明を並べず、聞きたいことだけを出す（ユーザー指摘 2026-10-09）。
            tr("接続中の %s がありません。\n\n%s %s を起動しますか？",
               "No %s is connected.\n\nLaunch %s %s?") % (name, name, ver),
            QMessageBox.Yes | QMessageBox.No)
        if ret == QMessageBox.Yes:
            self._launch_with(op)

    def _launch_with(self, op, more=()):
        """r145: 起動したら «今やろうとしていた操作» をそのまま実行する
        （ユーザー指摘 2026-10-09: Yes で起動しても Open が走らなかった）。more は続けて送る操作。"""
        app = op["app"]
        ctl = getattr(self, "_standby", None) if app == "maya" else None
        if ctl is not None and ctl.on():
            self._dcc_arm = op["arm"]
            self._launch_maya(op["code"], op["label"], op["log"], op["gate"])
            for o in more:
                ctl.join(o["code"], o["label"], o["log"], False, o["gate"])
        else:
            self._queue_after_launch(app, op["code"], op["label"], op["gate"])
            self._pending_after_launch["more"] = list(more)
            self._launch_blender() if app == "blender" else self._launch_maya()

    # ── 起動したら続きを実行する（r145）──────────────────────────────
    PENDING_LAUNCH_SEC = 300.0       # これを過ぎたら待つのをやめる
    PENDING_POLL_MS = 1500
    PENDING_SEEN_TIMES = 2           # 連続で «つながった» と見えたら送る

    def _queue_after_launch(self, dcc: str, code: str, label: str, gate=None):
        """起動待ちの操作を 1 つだけ覚える（新しいものが来たら差し替え）。

        code は既に «操作 ID 入り» に包まれているので、起動後に送っても
        二重実行にはならない（同じ ID は DCC 側が 1 回しか実行しない）。"""
        import time as _t
        self._pending_after_launch = {
            "dcc": dcc, "code": code, "label": label, "gate": gate,
            "t": _t.monotonic(), "seen": 0,
        }
        t = getattr(self, "_pending_launch_timer", None)
        if t is None:
            try:
                t = QTimer(self)          # 窓と一緒に片付く
            except Exception:
                t = QTimer()              # 窓を持たない呼び出し元（テスト等）
            t.setInterval(self.PENDING_POLL_MS)
            t.timeout.connect(self._poll_pending_after_launch)
            self._pending_launch_timer = t
        t.start()
        self.statusBar().showMessage(
            tr("起動後に実行します: %s", "Will run after launch: %s") % label)

    def _cancel_pending_after_launch(self):
        self._pending_after_launch = None
        t = getattr(self, "_pending_launch_timer", None)
        if t is not None:
            t.stop()

    def _poll_pending_after_launch(self):
        import time as _t
        p = getattr(self, "_pending_after_launch", None)
        if not p:
            self._cancel_pending_after_launch()
            return
        if _t.monotonic() - p["t"] > self.PENDING_LAUNCH_SEC:
            self._cancel_pending_after_launch()
            self.statusBar().showMessage(
                tr("起動待ちをやめました: %s", "Gave up waiting: %s") % p["label"],
                8000)
            return
        bridge = (self._bl_bridge if p["dcc"] == "blender" else self._bridge)
        try:
            if "to" in p:                 # 起動した Maya にだけ送る（待つ間に接続先を替えても変わらない）
                ports = _dt.ports_of(p["to"][0], p["dcc"]) if p["to"] else []
                bridge = _to_dcc(p["dcc"], ports[0], p["to"]) if ports else None
            ok = bridge is not None and bridge.is_connected(timeout=0.3)
        except Exception:
            ok = False
        if not ok:
            p["seen"] = 0
            return
        # 起動直後はポートが開いても «まだ動かせない» ことがあるので、
        # 続けて見えたことを確かめてから送る。
        p["seen"] += 1
        if p["seen"] < self.PENDING_SEEN_TIMES:
            return
        self._cancel_pending_after_launch()
        self.statusBar().showMessage(
            tr("起動しました。続けて実行します: %s",
               "Launched. Running now: %s") % p["label"])
        def _go():
            self._bridge_send_async(p["code"], p["label"], bridge=bridge)
            for o in p.get("more") or ():
                self._send_chosen(o, {"port": bridge.port, "who": bridge.who})
        if p.get("gate"):
            return self._stale_gate(*p["gate"], _go, port=bridge.port)
        _go()

    def _maya_local_setproject(self, path: str):
        """Maya 内起動時: workspace.mel があれば «プロジェクトをセットするか» を
        確認する（リモート時と同じコードをプロセス内で実行。r89）。"""
        from core.maya_project import setproject_code
        code = setproject_code(path)
        if code:
            try:
                exec(code, {})
            except Exception as _e:
                _swallow(_e, "ui/main_window.py:1558 _maya_local_setproject")

    def _maya_local_log(self, action: str, path: str, what: str, err: str = ""):
        """Maya 内起動時のログ（スクリプトエディタ）。what: start/done/fail/cancel。"""
        from core.dcc_log import maya_local, maya_local_messages
        m = maya_local_messages(action, path)
        if what == "fail":
            maya_local(m["fail"] + err, "error")
        elif what == "cancel":
            maya_local(m["cancel"], "warning")
        else:
            maya_local(m[what], "info")

    def _maya_open(self, path: str):
        if not self._inside_maya:
            p = escape_path(path)
            # 未保存確認は «Maya側で» confirmDialog を出す。
            # マネージャーからのリモート照会（recv待ち）はMayaビジー時に
            # UIをフリーズさせるため行わない。
            _msg = tr("現在のシーンに未保存の変更があります。\\n破棄して開きますか？",
                      "The current scene has unsaved changes.\\nDiscard and open?")
            from core.maya_project import setproject_code
            # r149: «開けたが読み込み中にエラーが出た» を «失敗» と分け、その場で
            # どうするかを聞く（core/maya_open_guard.py）。
            from core import maya_open_guard as _og
            inner = (
                _og.SRC +
                "import maya.cmds as cmds\n"
                "_r = 'open'\n"
                "if cmds.file(q=True, modified=True):\n"
                "    _r = cmds.confirmDialog(title='Maya File Manager',"
                " message=u'%s',"
                " button=['open', 'cancel'], defaultButton='cancel',"
                " cancelButton='cancel', dismissString='cancel')\n"
                "if _r == 'open':\n"
                % _msg
                # r89: workspace.mel があれば «プロジェクトをセットするか» を確認
                + setproject_code(path, indent="    ")
                + _og.open_stmt(p, indent="    ")
                + "else:\n"
                "    _mfm_result = 'Cancelled'\n"
            )
            code = "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % inner
            self._maya_send_or_prompt(
                code, tr("開く %s", "Open %s") % Path(path).name,
                log=(tr("開く", "Open"), path), opens=True)
            return
        act = tr("開く", "Open")
        self._maya_local_log(act, path, "start")
        try:
            import maya.cmds as cmds
            if cmds.file(query=True, modified=True):
                ret = QMessageBox.question(
                    self, tr("未保存の変更", "Unsaved Changes"),
                    tr("現在のシーンを保存しますか？", "Save the current scene?"),
                    QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel
                )
                if ret == QMessageBox.Cancel:
                    self._maya_local_log(act, path, "cancel")
                    return
                if ret == QMessageBox.Save:
                    cmds.file(save=True)
            self._maya_local_setproject(path)
            from core import maya_open_guard as _og
            _info = _og.open_in_this_maya(path)      # r149
            self._maya_local_log(act, path, "done")
            if _info:
                self.statusBar().showMessage(_og.status_text(Path(path).name, _info))
                self._ask_unlock_after_open(0, path, _info[0], arnold=(_info[3] == "a"))   # r150/r151
        except Exception as e:
            self._maya_local_log(act, path, "fail", str(e))
            QMessageBox.critical(self, tr("エラー", "Error"), str(e))

    def _maya_import(self, path: str):
        if not self._inside_maya:
            p = escape_path(path)
            # r91: 形式ごとの取り込みプラグインを必ず先にロードする
            #（obj/abc/usd はプラグイン未ロードだと «未対応形式» で失敗する）
            from core.dcc_caps import MAYA_PLUGIN_FOR_EXT
            plug = MAYA_PLUGIN_FOR_EXT.get(Path(path).suffix.lower())
            body = ("    cmds.loadPlugin('%s', quiet=True)\n" % plug) if plug else ""
            if Path(path).suffix.lower() == ".fbx":
                body += "    cmds.file('%s', i=True, type='FBX')\n" % p
            else:
                body += ("    cmds.file('%s', i=True, ignoreVersion=True,"
                         " mergeNamespacesOnClash=False)\n" % p)
            # エラーはMaya側のダイアログで表示（リファレンスと同方針）
            from core.maya_project import setproject_code
            inner = (
                "import maya.cmds as cmds\n"
                + setproject_code(path) +      # r89: プロジェクトのセット確認
                "try:\n" + body +
                "except Exception as _e:\n"
                "    cmds.confirmDialog(title='Maya File Manager',"
                " message=u'%s\\n' + str(_e), button=['OK'])\n"
                "    _mfm_result = 'Failed: ' + str(_e)\n"
                % tr("インポートに失敗しました:", "Failed to import:")
            )
            code = "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % inner
            self._maya_send_or_prompt(
                code, tr("インポート %s", "Import %s") % Path(path).name,
                log=(tr("インポート", "Import"), path))
            return
        act = tr("インポート", "Import")
        self._maya_local_log(act, path, "start")
        try:
            import maya.cmds as cmds
            self._maya_local_setproject(path)
            ext = Path(path).suffix.lower()
            from core.dcc_caps import MAYA_PLUGIN_FOR_EXT
            if MAYA_PLUGIN_FOR_EXT.get(ext):
                try:
                    cmds.loadPlugin(MAYA_PLUGIN_FOR_EXT[ext], quiet=True)
                except Exception as _e:
                    _swallow(_e, "ui/main_window.py:1665 _maya_import")
            if ext == ".fbx":
                from core.file_operations import fbx_import_maya
                fbx_import_maya(path)
            else:
                cmds.file(path, i=True, ignoreVersion=True,
                          mergeNamespacesOnClash=False)
            self._maya_local_log(act, path, "done")
        except Exception as e:
            self._maya_local_log(act, path, "fail", str(e))
            QMessageBox.critical(self, tr("インポートエラー", "Import Error"), str(e))

    def _on_maya_drop(self, action: str, paths, app: str = None, pid: int = None):
        """ブラウザから Maya/Blender のウィンドウへD&Dされた時のアクション実行。
        pid は落とした窓のプロセス（分からなければ 0。右クリックの経路では None）。
        app は落下先のプロセス（"maya"/"blender"）。右クリックの一括経路からは
        None（形式と選択中 DCC で決める）。リファレンスはダイアログを出さず
        デフォルトNamespaceを使う（複数ファイルのD&Dで連続ダイアログにならないように）。"""
        from ui.browser_panel import _mfm_log
        # r86: 同一パスの重複を除去（選択やD&Dで同じパスが2つ入る経路がある）。
        # 「1操作＝1回」の最終的な保証は _dcc_once（DCC 送信の直前）で行う。
        seen = set()
        uniq = []
        for p in (paths or []):
            if not p:
                continue
            k = os.path.normcase(os.path.abspath(p))
            if k in seen:
                _mfm_log("dcc-dispatch: 重複パスを除去 action=%s path=%r" % (action, p))
                continue
            seen.add(k)
            uniq.append(p)
        paths = uniq
        if not paths:
            return
        if app and pid is not None and not self._inside_maya:
            self._drop_target(pid, app)
        if action in ("save_scene", "export_selection"):          # r70
            self._dcc_save_dialog(app or self._dcc,
                                  "export" if action == "export_selection" else "save",
                                  paths[0])
            return
        if action == "run_script":                                  # r90
            for p in paths:
                self._maya_run_script(p)
            return
        if action == "open":
            from core import dcc_caps
            tgt = [p for p in paths if dcc_caps.supports(
                app or dcc_for_path(p, self._dcc), "open", p)]
            self._dcc_open((tgt or paths)[0], app)
        elif action == "import":
            for p in paths:
                self._dcc_import(p, app)
        elif action == "reference":
            for p in paths:
                self._dcc_reference(p, app, ask_ns=False)
        elif action == "reference_ask":      # 右クリック単一: Namespace を確認
            self._dcc_reference(paths[0], app, ask_ns=True)

    # ---- DCC からの保存／書き出し（r70） ------------------------------------

    def _connected_scene_name(self, dcc: str) -> str:
        """接続コンボのラベル «Maya 2026 — scene.ma (:20261)» からシーン名を取る
        （スキャン時点のスナップショット。リモート照会はしない）。"""
        combo = self._bl_conn_combo if dcc == "blender" else getattr(self, "_conn_combo", None)
        if combo is None or combo.itemData(combo.currentIndex()) is None:
            return ""
        label = combo.currentText()
        if " — " not in label:
            return ""
        scene = label.split(" — ", 1)[1].rsplit(" (:", 1)[0].strip()
        return "" if scene in (tr("無題", "untitled"), "untitled") else scene

    def _dcc_save_dialog(self, dcc: str, mode: str, target: str):
        """右クリック「シーンを保存」「選択を書き出し」。target はフォルダ
        （空白右クリック）または単一ファイル（名前欄の初期値）。"""
        from ui.save_dialog import SaveDialog
        dcc = "blender" if dcc == "blender" else "maya"
        from core import fast_stat as _fs
        if _fs.real_dir(target, unknown=not os.path.splitext(target)[1]):
            folder, initial = target, ""
        else:
            folder, initial = os.path.dirname(target), os.path.basename(target)
        # r146（ユーザー報告 2026-10-11「命名ルールが意味がわからない壊れ方」）:
        # ここで «接続中の Maya のシーン名» を初期値に入れていたせいで、
        # 保存ダイアログ側が «ユーザーがファイルを選んでいる» と誤解し、
        # 自動命名が一度も働かなかった（r140 の仕様は «何も選ばずに保存» なら
        # 自動命名、«選んでいる» ならその名前、というもの）。
        # 選択由来かどうかを明示して渡す。
        picked = bool(initial)
        if not initial and mode == "save":
            initial = self._connected_scene_name(dcc)
        extra = []
        if dcc != "blender" and mode == "export":
            # 2026-12-17: 接続中の Maya のツールで増える書き出し形式（mGear の .sgt など）
            try:
                from core import dcc_tool_actions as dta
                br = self._connected_maya_bridge() if hasattr(self, "_connected_maya_bridge") else None
                port = getattr(br, "port", None) if br is not None else None
                avail = (self.__dict__.get("_tool_avail") or {}).get(self._tools_key(port)) if port else None
                extra = [e for e, _a in dta.export_exts(avail or {})]
            except Exception as _e:
                _swallow(_e, "ui/main_window_dcc.py save dialog extra exts")
        dlg = SaveDialog(dcc, mode, folder, initial, self._sm,
                         parent=self.window(), initial_is_selection=picked, extra_exts=extra)
        # r146（ユーザー指示 2026-10-15）:
        #   「maya のシーン保存の際に manager 本体を触れなくなっています。
        #     全てのウィンドウで拘束するなと伝えたはずですが？」
        # そのとおり。ここだけ «返り値を待たないと処理が組めない» という理由で
        # モーダルにしていたが、待つ必要は無い。**押された時に続きをやる**
        # 形に変えれば、開いている間もマネージャーを普通に使える。
        dlg.setWindowModality(Qt.NonModal)
        dlg.setModal(False)

        def _accepted():
            path, code = dlg.result_path(), dlg.dcc_code()
            if not path:
                return
            self._dcc_save_accepted(dcc, mode, path, code)

        dlg.accepted.connect(_accepted)
        if dcc == "maya":
            self._fetch_fbx_presets(dlg)
        # 非モーダルなので、参照を持っていないと回収されて消える
        self._save_dialogs = [d for d in getattr(self, "_save_dialogs", [])
                              if d is not None and _is_alive(d)]
        self._save_dialogs.append(dlg)
        dlg.finished.connect(
            lambda _r=0, d=dlg: self._save_dialogs.remove(d)
            if d in self._save_dialogs else None)
        # show() だけで Qt が前に出す。activateWindow は呼ばない
        # （«前面化はコンパクトの開閉だけ» という決まりを崩さないため）。
        dlg.show()
        dlg.raise_()

    def _fetch_fbx_presets(self, dlg):
        """接続中の Maya に FBX 書き出しプリセットの一覧を聞き、保存ダイアログへ入れる
        （r157、島添さん指示 2026-11-28「接続されている maya の FBX のプリセットを呼び出し、
        その設定で書き出せる様に」）。応答は待たずに裏で聞く（ダイアログは先に開く）。"""
        from core import dcc_save as _ds
        code = _ds.fbx_presets_code()
        if self._inside_maya:
            try:
                dlg.set_fbx_presets(_ds.parse_fbx_presets(eval(code, {})))
            except Exception as e:
                _swallow(e, "ui/main_window_dcc.py _fetch_fbx_presets(inside)")
                dlg.set_fbx_presets(None)
            return
        bridge = getattr(self, "_bridge", None)
        if bridge is None:
            dlg.set_fbx_presets(None)
            return

        def _work():
            return bridge.send_python(code, timeout=4.0, tag="FBX プリセット一覧")

        def _after(res):
            if not _is_alive(dlg):
                return
            ok, reply = res if isinstance(res, tuple) else (False, None)
            dlg.set_fbx_presets(_ds.parse_fbx_presets(reply) if ok else None)
        self._run_bg(_work, _after)

    def _dcc_save_accepted(self, dcc: str, mode: str, path: str, code: str):
        """保存ダイアログの OK の続き。

        r150（ユーザー指摘 2026-11-18、H-15）:「Manager からの実行なのに、静かに
        maya 側で出ていて何が起きているのか気づくまでに時間がかかりました。Manager で
        意思決定し、Manager で保存が終わらないと駄目です」
        → 上書き先が読み取り専用なら、**送る前に Manager で** 聞き、チェックアウト／
        読み取り専用の解除も Manager が行ってから送る（core/save_target_guard.py）。"""
        from core import save_target_guard as _sg
        if _sg.needs_fix(path):
            self._ask_readonly_then(
                path, lambda: self._dcc_save_accepted(dcc, mode, path, code))
            return
        label = (tr("選択を書き出し %s", "Export Selection %s")
                 if mode == "export"
                 else tr("シーンを保存 %s", "Save Scene %s")) % Path(path).name
        act = (tr("選択を書き出し", "Export Selection") if mode == "export"
               else tr("シーンを保存", "Save Scene"))
        # r123: ダイアログの OK が二重に届けば二度保存／二度書き出しに
        # なる（«1 操作 = 1 回» の原則）。共通ガードを通す。
        kind = "export" if mode == "export" else "save"
        if not self._dcc_once(kind, path, dcc):
            return
        self._dcc_begin_op(kind, path, dcc)
        try:
            self._dcc_save_send(dcc, code, label, act, path)
        finally:
            self._dcc_end_op()

    def _p4_provider(self):
        try:
            from core.integrations import get_manager
            return next((x for x in get_manager().providers
                         if getattr(x, "key", "") == "p4"), None)
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _p4_provider")
            return None

    def _ask_readonly_then(self, path: str, proceed, note: str = "", allow_co: bool = True,
                           status="?", declined=None, cover=None):
        """上書き先が読み取り専用の時に Manager で聞く（r150）。書き込めるように
        なったら proceed() を呼ぶ。断った時はファイルに触らない。

        r154（ユーザー指示 2026-11-24）: 聞く前に Perforce の状態（p4 fstat）を調べ、
        «チェックアウトが要るか・他の人がチェックアウト中か・排他ロックか・最新か» で
        選択肢と一言を決める。排他ロック中・管理外ならチェックアウトは出さず、
        書き込み可能にして保存（UE の Make Writable）と保存しないだけにする。"""
        from core import save_target_guard as _sg
        t = _sg.texts()
        name = Path(path).name
        prov = self._p4_provider()
        if status == "?":
            fcmd = _sg.p4_fstat_cmd(prov, path) if allow_co else None
            if fcmd:
                ov = _p4_busy(self, cover, tr("Perforce を確認中", "Checking Perforce"))

                def _got(st):
                    ov.stop()
                    self._ask_readonly_then(path, proceed, note, allow_co, st,
                                            declined=declined, cover=cover)
                self._run_bg(lambda: _sg.run_fstat(fcmd, path), _got)
                return
            status = None
        cmd_full = _sg.p4_edit_cmd(prov, path)
        keys = _sg.choice_keys(status, bool(cmd_full))
        if not allow_co:
            keys = [k for k in keys if k != "co"]      # チェックアウトに失敗した後は出さない
        cmd = cmd_full if "co" in keys else None
        buttons = [t[k] for k in keys]
        off = [t[k] for k in _sg.disabled_keys(status) if k in keys]
        if off:
            cmd = None                     # 押せないボタンは実行もしない
        # r154（島添さん指示 2026-11-24）: 状態を端的な 1 文で（«チェックアウトされていません»
        # «他のユーザー（…）にチェックアウトされています» «読み取り専用です» 等）
        main, extra = _sg.status_lines(status, bool(cmd_full), _sg.note_texts())
        if extra:
            note = (extra + "\n" + note) if note else extra

        def _chosen(ans):
            if ans == t["co"] and cmd:
                self.statusBar().showMessage(t["co_running"] % name)
                ov = _p4_busy(self, cover, tr("チェックアウト中", "Checking out"))

                def _after(res):
                    ov.stop()
                    ok, out = res
                    if ok:
                        self.statusBar().showMessage(t["co_done"] % name)
                        proceed()
                    else:
                        self._ask_readonly_then(path, proceed,
                                                note=t["co_fail"] + "\n" + (out[:600] or "-"),
                                                allow_co=False, status=status, declined=declined,
                                                cover=cover)
                self._run_bg(lambda: _sg.run_p4_edit(cmd, path), _after)
            elif ans in (t["rw"], t["unro"]):
                ok, err = _sg.make_writable(path)
                if ok:
                    proceed()
                else:
                    ask_choice(self, t["rw_fail"], err, [t["no"]],
                               lambda _a: declined() if declined is not None else None)
            else:
                _sg.log("declined", False, path)
                self.statusBar().showMessage(t["cancelled"] % name)
                if declined is not None:
                    declined()

        ask_choice(self, name + "\n" + main, note, buttons, _chosen, disabled=off)

    def _ask_unlock_after_open(self, port: int, path: str, n_lines: int, arnold: bool = False):
        """«エラー付きで開けた» シーンを上書き保存できるようにするか、Manager で聞く（r150）。
        詳細は Maya のスクリプトエディターに書いてある。
        r151: エラーが Arnold のアトリビュートで、mtoa が入っているのに読み込まれて
        いない時は «Arnold を読み込んで開き直す» を先頭に出す（ユーザー指示 2026-11-19）。"""
        from core import maya_open_guard as _og
        t = _og.ask_texts()
        ta = _og.arnold_texts()
        who = _dt.owner(port) if port else None       # 答えを待つ間に替わった Maya へは送らない

        def _send_code(code, label):
            if self._inside_maya:
                try:
                    self._on_bridge_done(True, label, eval(code, {}))
                except Exception as e:
                    QMessageBox.warning(self, tr("エラー", "Error"), str(e))
                return
            bridge = _to_maya(port, who) if port else self._bridge

            def _work():
                return bridge.send_python(code, timeout=60.0, tag=label)

            def _after(res):
                ok, reply = res
                self._on_bridge_done(bool(ok), label, reply)
            self._run_bg(_work, _after)

        def _chosen(ans):
            if arnold and ans == ta["reopen"]:
                # 応答は «開く» と同じ形で返るので、名前も «開く» にそろえる
                _send_code(_og.arnold_code(path), tr("開く %s", "Open %s") % Path(path).name)
                return
            if ans != t["yes"]:
                self.statusBar().showMessage(
                    _og.status_text(Path(path).name, (n_lines, "kept")))
                return
            label = tr("上書き保存を許可 %s", "Allow saving %s") % Path(path).name
            if self._inside_maya:
                try:
                    self._show_unlock_result(label, _og.unlock_in_this_maya(path))
                except Exception as e:
                    QMessageBox.warning(self, tr("エラー", "Error"), str(e))
                return
            bridge = _to_maya(port, who) if port else self._bridge
            code = _og.unlock_code(path)

            def _send():
                return bridge.send_python(code, timeout=6.0, tag=label)

            def _after(res):
                ok, reply = res
                self._on_bridge_done(bool(ok), label, reply)
            self._run_bg(_send, _after)

        if arnold:
            ask_choice(self, ta["text"], ta["info"], [ta["reopen"], t["yes"], t["no"]], _chosen)
        else:
            ask_choice(self, t["text"], t["info"], [t["yes"], t["no"]], _chosen)

    def _show_arnold_result(self, label: str, res: str):
        """«Arnold を読み込んで開き直す» の結果（r151）。"""
        from core import maya_open_guard as _og
        ta = _og.arnold_texts()
        nm = label.rsplit(" ", 1)[-1]
        if res == "ok":
            self.statusBar().showMessage(ta["done"] % nm)
        elif res == "modified":
            self.statusBar().showMessage(ta["modified"] % nm)
        elif res.startswith("loadfail"):
            ask_choice(self, ta["loadfail"], res.split(":", 1)[-1], ["OK"], lambda _a: None)
        else:
            self.statusBar().showMessage(
                tr("Maya のシーンが変わっていたため、何もしていません: %s",
                   "The Maya scene has changed; nothing was done: %s") % nm)

    def _show_unlock_result(self, label: str, res):
        nm = label.split(" ", 1)[1] if " " in label else label
        if res == "ok":
            from core import maya_open_guard as _og
            self.statusBar().showMessage(_og.ask_texts()["done"] % nm)
        else:
            self.statusBar().showMessage(
                tr("Maya のシーンが変わっていたため、何もしていません: %s",
                   "The Maya scene has changed; nothing was done: %s") % nm)

    def _run_bg(self, work, done):
        """work() を別スレッドで実行し、結果で done(result) を UI スレッドで呼ぶ
        （p4 や Maya の応答待ちで UI を止めない）。"""
        import threading
        keep = self.__dict__.setdefault("_ui_calls", [])
        call = _UiCall(done, keep)

        def _go():
            try:
                res = work()
            except Exception as e:
                res = (False, str(e))
            call.sig.emit(res)
        threading.Thread(target=_go, daemon=True, name="mfm-bg").start()

    def _dcc_save_send(self, dcc, code, label, act, path):
        if dcc == "blender":
            self._blender_send_or_prompt(code, label, log=(act, path))
        elif self._inside_maya:
            try:
                from core.dcc_log import wrap_maya
                res = eval(wrap_maya(code, act, path), {})   # プロセス内で実行（ログ付き）
                if str(res).startswith("Error:"):
                    QMessageBox.warning(self, tr("連携エラー", "Bridge Error"), str(res))
                else:
                    self.statusBar().showMessage(label)
            except Exception as e:
                QMessageBox.critical(self, tr("連携エラー", "Bridge Error"), str(e))
        else:
            self._maya_send_or_prompt(code, label, log=(act, path))

    def _maya_reference(self, path: str, ask_ns: bool = True):
        # デフォルトNamespace: ファイル名を「.」区切りした先頭（例: chr_A.v012.ma → chr_A）
        default_ns = Path(path).name.split(".")[0] or "ref"
        if not self._inside_maya:
            if ask_ns:
                ns, ok = QInputDialog.getText(
                    self, "Namespace",
                    tr("Namespace を入力:", "Enter namespace:"),
                    text=default_ns)
                if not ok:
                    return
            else:
                ns = default_ns
            ns = ((ns or default_ns).replace("'", "").replace('"', "").strip()
                  or default_ns)
            p = escape_path(path)
            # エラーはMaya側のダイアログで表示する（応答は待たない方針のため、
            # 握りつぶすと「何も起きない」ように見えてしまう）
            from core.maya_project import setproject_code
            from core.dcc_caps import MAYA_PLUGIN_FOR_EXT
            _plug = MAYA_PLUGIN_FOR_EXT.get(Path(path).suffix.lower())
            inner = (
                "import maya.cmds as cmds\n"
                + setproject_code(path)     # r89: % 書式の外（後続リテラルだけが書式対象）
                + (("try:\n    cmds.loadPlugin(%r, quiet=True)\n"
                    "except Exception:\n    pass\n" % _plug) if _plug else "") +  # r91
                "try:\n"
                "    cmds.file('%s', reference=True, namespace='%s',"
                " ignoreVersion=True, mergeNamespacesOnClash=False)\n"
                "except Exception as _e:\n"
                "    cmds.confirmDialog(title='Maya File Manager',"
                " message=u'%s\\n' + str(_e), button=['OK'])\n"
                "    _mfm_result = 'Failed: ' + str(_e)\n"
                % (p, ns,
                   tr("リファレンスに失敗しました:", "Failed to reference:"))
            )
            code = "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % inner
            self._maya_send_or_prompt(
                code, tr("リファレンス %s", "Reference %s") % Path(path).name,
                log=(tr("リファレンス", "Reference") + " [ns:%s]" % ns, path))
            return
        try:
            import maya.cmds as cmds
            if ask_ns:
                ns, ok = QInputDialog.getText(
                    self, "Namespace",
                    tr("Namespace を入力:", "Enter namespace:"),
                    text=default_ns)
                if not ok:
                    return
            else:
                ns = default_ns
            act = tr("リファレンス", "Reference") + " [ns:%s]" % (ns or default_ns)
            self._maya_local_setproject(path)
            self._maya_local_log(act, path, "start")
            from core.dcc_caps import MAYA_PLUGIN_FOR_EXT
            _plug = MAYA_PLUGIN_FOR_EXT.get(Path(path).suffix.lower())
            if _plug:
                try:
                    cmds.loadPlugin(_plug, quiet=True)
                except Exception as _e:
                    _swallow(_e, "ui/main_window.py:1835 _maya_reference")
            try:
                cmds.file(path, reference=True, namespace=ns or default_ns,
                          ignoreVersion=True, mergeNamespacesOnClash=False)
            except Exception as e:
                self._maya_local_log(act, path, "fail", str(e))
                raise
            self._maya_local_log(act, path, "done")
        except Exception as e:
            QMessageBox.critical(self, tr("リファレンスエラー", "Reference Error"), str(e))

    # ------------------------------------------------------------------
    # Maya version (standalone)
    # ------------------------------------------------------------------

    def _on_maya_version_changed(self, idx: int):
        """ヘッダーの «起動する Maya» を切り替えた時。

        r119: ここで set_maya_version() を呼んではいけない。
        これは «次に起動する Maya を選ぶ» だけの操作なのに、
        «バージョン別の履歴/ブックマーク» の箱まで切り替えてしまい、
        プルダウンを触っただけでブックマークが消えたように見えていた
        （ユーザー指摘 2026-10-01）。スタンドアロンが主な使い方なので
        実害が大きい。バージョン別の箱は «Maya の中で動いている時» に
        だけ意味を持たせる（起動時に一度だけ決める）。"""
        inst = self._maya_combo.itemData(idx)
        if isinstance(inst, MayaInstallation):
            self._maya_inst = inst
            self._sm.set("last_maya_version", str(inst.version), save=False)
        elif isinstance(inst, BlenderInstallation):
            self._blender_inst = inst
        if getattr(self, "_standby", None) is not None:
            self._standby.sync()           # 選んだ版で待たせ直す

    def _current_maya_profile(self):
        """コンボで選ばれている起動プロファイル（無ければ None）。"""
        try:
            i = self._maya_combo.currentIndex()
            profs = getattr(self, "_maya_profiles", [])
            if 0 <= i < len(profs):
                return profs[i]
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _current_maya_profile")
        return None

    def _maya_launch_env(self):
        """起動時に足す環境変数（r146）。共通 → プロファイル個別の順に重ねる。

        MAYA_UI_LANGUAGE のように «Maya が起動時に読む» ものは引数では渡せない
        ので、ここで環境に載せる（ユーザー指示 2026-10-13）。"""
        from core.maya_version import parse_env_text
        out = {}
        for text in (str(self._sm.get("maya_extra_env", "") or ""),
                     str((self._current_maya_profile() or {}).get("env", ""))):
            if text.strip():
                out.update(parse_env_text(text))
        return out

    def _maya_launch_wrapper(self):
        """maya.exe の代わりに走らせる .bat / .exe（r146）。無ければ ""。"""
        return str((self._current_maya_profile() or {}).get("wrapper", "")).strip()

    def _maya_launch_args(self):
        """起動に渡す追加引数。共通引数 → プロファイル個別の順に並べる。"""
        import shlex
        out = []
        for text in (str(self._sm.get("maya_extra_args", "") or ""),
                     str((self._current_maya_profile() or {}).get("args", ""))):
            text = text.strip()
            if not text:
                continue
            try:
                out += shlex.split(text, posix=False)
            except ValueError:
                out += text.split()
        return out

    def _open_maya_launch_setup(self):
        """Maya の起動設定（バージョン・引数・表示名）。r119。"""
        # r119: 非モーダル。返り値ではなく accepted で受ける。
        from ui.maya_launch_dialog import MayaLaunchDialog
        from ui.dialog_util import show_tool_window
        versions = [str(i.version) for i in reversed(self._maya_installs)]

        def _make():
            d = MayaLaunchDialog(self._sm, versions, self)
            d.accepted.connect(self._populate_version_combos)
            return d
        show_tool_window(self, "_maya_launch_dlg", _make)

    def _launch_maya(self, code="", label="", log=None, gate=None):
        """Maya を起動する入口（起動ボタンも «開く» もここを通る）。

        裏起動がオンなら待機中の Maya を呼び出し、無ければ普通に起動する。
        code は裏起動がオンの時だけ渡る（つながった後に、その Maya へ送る操作）。"""
        ctl, fb = getattr(self, "_standby", None), getattr(self, "_launching", None)
        if fb is not None:
            if not code and (fb.busy("maya") or (ctl is not None and ctl.just_pressed())):
                self.statusBar().showMessage(tr("Maya を起動しています", "Maya is starting"), 6000)
                return                                # もう 1 つは立ち上げない
            fb.begin("maya")
        if ctl is not None and ctl.open(code, label, log, gate):
            return
        self._start_maya(code, label, log, gate, again=fb is not None)

    def _point_to_launched(self, port, pid, present):
        """接続先を、いま起動した（呼び出した）Maya へ向ける。"""
        self._launched_is(port, _dt.who_of(pid))
        # r138: 起動中のこの Maya へ接続を向けておく（待たない）
        # r146: PID も渡す（予約したポートに来なくても当人を見分ける）
        self._claim_launched_port("maya", port, pid=pid, present=present)

    def _launched_is(self, port, who, app="maya"):
        """起動した相手を接続先にする。who がまだ分からない（ラッパー経由）間は、つながらない扱い。"""
        self._target_bridge(app).set_port(int(port), who)
        _dt.save(self._sm, port, who, app)
        if who:
            _dt.CHOSEN.add(who)
        p = getattr(self, "_pending_after_launch", None)
        if p and p["dcc"] == app and not p.get("to"):
            p["to"] = who

    def _start_maya(self, code="", label="", log=None, gate=None, again=False):
        """普通の起動。code 付き（裏起動がオンの時）は、起動ごとに別の Maya なので間隔で止めない。"""
        fb = getattr(self, "_launching", None)
        if not code and not again and not self._launch_allowed("maya"):
            if fb is not None:
                fb.end("maya")
            return
        inst = self._maya_inst
        if fb is not None:
            fb.begin("maya")
        if not inst:
            if fb is not None:
                fb.end("maya")
            QMessageBox.warning(self, tr("エラー", "Error"),
                                tr("Maya バージョンが選択されていません。",
                                   "No Maya version is selected."))
            return
        try:
            # 連携用 commandPort 付きで起動（スタンドアロンから開く/インポート/
            # リファレンスを送り込めるようにする）。複数Maya同時起動に備えて
            # レンジ内の空きポートを割り当て、起動したMayaへ接続先を切り替える。
            # r152（2026-11-21）: 空きポートと «起動前からいた Maya» を同じ走査で取る
            ctl = getattr(self, "_standby", None)
            port, present = free_port_and_present(reserved=ctl.reserved()) if ctl is not None \
                else free_port_and_present()
            extra = self._maya_launch_args()
            proc = launch_maya(inst, extra_args=extra or None, command_port=port,
                               env_extra=self._maya_launch_env() or None,
                               wrapper=self._maya_launch_wrapper())
            # ラッパーの時の pid は Maya の物ではない
            if fb is not None:
                fb.follow("maya", None if self._maya_launch_wrapper() else getattr(proc, "pid", None))
            self._point_to_launched(port, None if self._maya_launch_wrapper() else getattr(proc, "pid", None), present)
            if ctl is not None:
                ctl.launched(proc, port, self._maya_launch_wrapper(), code, label, log, gate)
            self.statusBar().showMessage(
                tr("Maya %s を起動しました（連携ポート :%d）%s",
                   "Launched Maya %s (bridge port :%d)%s")
                % (inst.version, port,
                   ("  " + " ".join(extra)) if extra else ""))
            # Maya起動には時間がかかるため、少し置いて接続リストを再スキャン
            for delay in (8000, 20000, 40000):
                QTimer.singleShot(delay, self._refresh_maya_connections)
            self._watch_launch(proc, "Maya %s" % inst.version)
        except Exception as e:
            if fb is not None:
                fb.end("maya")
            QMessageBox.critical(self, tr("起動エラー", "Launch Error"), str(e))

    LAUNCH_EARLY_EXIT_MS = 6000

    def _watch_launch(self, proc, label):
        """起動した直後に «失敗して終わった» なら知らせる（r146）。

        ユーザー報告 2026-10-31「バッチファイルを指定しても Maya が起動しない」:
        以前は失敗しても何も出ず、理由も残らなかった。ラッパーの bat が
        エラーで終わった時（場所の間違い・中の命令の失敗）は、
        logs/mfm_launch.log の最後を添えて出す。
        «start で Maya を起動してすぐ終わる» bat は 0 で終わるので出ない。"""
        def _check():
            try:
                rc = proc.poll()
            except Exception:
                return
            if rc is None or rc == 0:
                return
            from core.maya_version import launch_log, launch_log_tail
            launch_log("launch: %s exited early (code %s)" % (label, rc))
            tail = launch_log_tail(12)
            cmdline = getattr(proc, "mfm_cmdline", "")
            msg = tr("%s の起動に失敗しました（終了コード %s）。",
                     "%s failed to start (exit code %s).") % (label, rc)
            if getattr(proc, "mfm_wrapper", ""):
                msg += "\n\n" + tr("ラッパー: %s", "Wrapper: %s") % proc.mfm_wrapper
            if cmdline:
                msg += "\n\n" + tr("実行した内容:", "Command:") + "\n" + cmdline
            if tail:
                msg += "\n\n" + tr("記録（logs/mfm_launch.log の最後）:",
                                   "Log (end of logs/mfm_launch.log):") + "\n" + tail
            QMessageBox.warning(self, tr("起動エラー", "Launch Error"), msg)
        QTimer.singleShot(self.LAUNCH_EARLY_EXIT_MS, _check)

    # ------------------------------------------------------------------
    # Dialogs
    # ------------------------------------------------------------------


# ── r146（2026-11-16）: «実行中» の印（送り先ごと）の出し入れ ─────────────────────────
# {ポート: ((種別, パス, アプリ), 送った時刻)} を窓ごとに 1 つ持つ。ポートが
# 分からない呼び出し元（ブリッジを持たない軽いスタブ等）は None の 1 枠に
# まとまる＝従来と同じ。メソッドにしないのは、_dcc_once だけを借りて使う
# 呼び出し元（テストの最小スタブ）でもそのまま動くようにするため。
class _UiCall(QObject):
    """別スレッドの結果を UI スレッドで受ける（r150）。受け手が QObject の
    メソッドなので、スレッドを跨ぐ合図は UI スレッドで実行される。"""
    sig = Signal(object)

    def __init__(self, fn, keep):
        super().__init__()
        self._fn, self._keep = fn, keep
        keep.append(self)              # 結果が届くまで回収させない
        self.sig.connect(self._run)

    def _run(self, res):
        try:
            self._fn(res)
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py _UiCall")
        finally:
            if self in self._keep:
                self._keep.remove(self)


class _NoBusy:
    def stop(self):
        pass


def _p4_busy(win, cover, text):
    """Perforce の返事を待つ間の表示（r161）。cover（保存を始めた窓）があれば覆い、
    無ければメインウィンドウに札だけ出す（下の操作はそのまま使える）。"""
    from core.compat import QWidget
    target = cover or win
    if not isinstance(target, QWidget):
        return _NoBusy()
    from ui.busy_overlay import BusyOverlay
    return BusyOverlay(target, text, block=cover is not None)


def ask_choice(parent, text: str, info: str, buttons, on_choice, disabled=()):
    """Manager で短く聞く（r150）。

    * 非モーダル（«全てのウィンドウで拘束するな» r146 の決まり）。押された時に
      on_choice(ボタンの文字) を呼ぶ。閉じるボタン・Esc は最後のボタン扱い。
    * 常に手前（WindowStaysOnTopHint）。送った先の Maya が前に出ているので、
      これが無いと Manager の後ろに隠れて «気づかない» になる。activateWindow は
      呼ばない（前面化はコンパクトの開閉だけ、の決まり）。
    * disabled の文字のボタンは «見せるが押せない»（r154）。
    テストはこの関数を差し替える。"""
    box = QMessageBox(parent.window() if parent is not None else None)
    box.setWindowTitle("Maya File Manager")
    box.setIcon(QMessageBox.Warning)
    box.setText(text)
    if info:
        box.setInformativeText(info)
    btns = [box.addButton(b, QMessageBox.AcceptRole if i == 0 else QMessageBox.RejectRole)
            for i, b in enumerate(buttons)]
    for b, w in zip(buttons, btns):
        if b in disabled:
            w.setEnabled(False)
    box.setEscapeButton(btns[-1])
    box.setDefaultButton(next((w for b, w in zip(buttons, btns) if b not in disabled), btns[-1]))
    box.setWindowModality(Qt.NonModal)
    box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    box.setAttribute(Qt.WA_DeleteOnClose, True)
    done = []

    def _clicked(b):
        if done:
            return
        done.append(1)
        try:
            on_choice(buttons[btns.index(b)] if b in btns else buttons[-1])
        except Exception as _e:
            _swallow(_e, "ui/main_window_dcc.py ask_choice")
    box.buttonClicked.connect(_clicked)
    box.finished.connect(lambda *_a: _clicked(btns[-1]))
    keep = parent.__dict__.setdefault("_ask_boxes", []) if parent is not None else []
    keep.append(box)
    box.destroyed.connect(lambda *_a, b=box: keep.remove(b) if b in keep else None)
    box.show()
    box.raise_()
    return box


def _dcc_pend_map(win) -> dict:
    m = win.__dict__.get("_dcc_pend")
    if m is None:
        m = {}
        win.__dict__["_dcc_pend"] = m
    return m


def _dcc_port_of(bridge):
    try:
        p = getattr(bridge, "port", None)
        return int(p) if p else None
    except (TypeError, ValueError):
        return None


def _dcc_target_port(win, app):
    """その DCC へ «今» 送るとしたら、どのポートへ行くか。"""
    name = "_bl_bridge" if (app or "") == "blender" else "_bridge"
    return _dcc_port_of(getattr(win, name, None))


def _dcc_pending_for(win, port):
    """その送り先の «実行中» の印 (key, 時刻)。無ければ None。
    最後の歯止め（DESTRUCTIVE_HOLD_SEC）を過ぎた印はここで捨てる。"""
    import time as _t
    m = _dcc_pend_map(win)
    hit = m.get(port)
    if hit is None:
        return None
    if (_t.monotonic() - hit[1]) >= DESTRUCTIVE_HOLD_SEC:
        m.pop(port, None)
        return None
    return hit
