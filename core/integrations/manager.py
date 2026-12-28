# -*- coding: utf-8 -*-
"""統括マネージャ: プロバイダ検出、状態キャッシュ、ワーカー実行、UIへの通知。

UIスレッドから呼んでよいのは status_for() / providers_for() / actions_for() /
request_status() / refresh() / summary() のみ（全て辞書参照 or キュー投入）。
"""
from core.diag import swallow as _swallow  # r112

import itertools
import os
import queue
import threading
import time

from core.compat import QObject, Signal

# r121: ログは «ツールフォルダ» ではなく «ユーザーフォルダ» へ出す。
# 従来は __file__ から 3 つ上（＝ツールフォルダ直下）に書いていたが、
# EXE 版では展開先の一時フォルダになるため **ログが一切残らず**、
# 「EXE だけ連携が効かない」の原因究明ができなかった（2026-10-05）。
# Maya 連携ログ（mfm_maya.log）と同じ置き場に揃える。
def _resolve_log_path():
    try:
        from core.log_dir import user_log_dir
        return os.path.join(user_log_dir(), "mfm_integrations.log")
    except OSError:
        return os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))), "mfm_integrations.log")


_LOG_PATH = _resolve_log_path()
_LOG_MAX_BYTES = 2 * 1024 * 1024
try:
    # r126: **起動ごとの «上書き» をやめた。** マネージャーを 2 つ開くと、
    # 後から起動した方が相手のログを消してしまい、調査のときに
    # «片方の記録が丸ごと無い» 状態になっていた。追記にして、
    # 大きくなり過ぎた時だけ 1 世代だけ退避する。
    if os.path.exists(_LOG_PATH) and os.path.getsize(_LOG_PATH) > _LOG_MAX_BYTES:
        try:
            os.replace(_LOG_PATH, _LOG_PATH + ".1")
        except OSError:
            pass
    with open(_LOG_PATH, "a", encoding="utf-8") as _f:
        _f.write("=== 外部サービス連携ログ 開始 pid=%d ===\n" % os.getpid())
except OSError:
    pass


def _ilog(msg: str):
    """連携の検出・判定結果をツールフォルダ直下へ記録（調査用、常時）。

    r126: マネージャーが複数あっても混ざらないよう pid を添える。"""
    try:
        import datetime
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s pid=%d] %s\n"
                    % (datetime.datetime.now().strftime("%H:%M:%S"),
                       os.getpid(), msg))
    except OSError:
        pass

from .base import norm, resolve_link_prefix
from .git_provider import GitProvider
from .svn_provider import SvnProvider
from .p4_provider import P4Provider
from .cloud_provider import CloudProvider


IDLE_SEC = 30.0      # 仕事が無ければスレッドを終える（Maya の中で入れ直しても増えない）


class IntegrationManager(QObject):
    WORKERS = 3          # r156: 状態取得を並べて走らせる本数
    # ディレクトリ（表示上のパス）の状態が更新された
    status_updated = Signal(str)
    # 検出が完了した
    detected = Signal()
    # 操作（CLI）が終了した: (ok, provider_label, message)。ワーカーから emit
    # されるため UI 側は QueuedConnection で受ける（Signal 既定で自動）。
    action_finished = Signal(bool, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.providers = [GitProvider(), SvnProvider(), P4Provider(),
                          CloudProvider()]
        for _p in self.providers:
            _p.log = _ilog   # プロバイダ内の判定経緯もログへ
            _p.report = (lambda ok, msg, _label=_p.label:
                         self._on_action_report(ok, _label, msg))
        self.enabled = True
        self._detected = False
        self._status = {}        # norm(表示パス) -> (provider_key, state)
        self._dir_providers = {} # norm(表示ディレクトリ) -> [(provider, root, eff_dir)]
        self._dir_ts = {}        # norm(表示ディレクトリ) -> 取得時刻
        # r146（2026-11-12）: «初めて見るフォルダ» を «取り直し» より先に処理する。
        # 自動更新の対象を開いているカラム全部へ広げたので、窓が前面に戻った
        # 直後は取り直しが何本か並ぶ。その後ろに新しく開いたフォルダが並ぶと、
        # バッジが出るまで待たされる。優先度 0 = 初回・手動・検出、1 = 取り直し。
        # 同じ優先度の中は積んだ順（従来どおり）。
        self._queue = queue.PriorityQueue()
        self._queue_seq = itertools.count()
        self._pending = set()
        self._lock = threading.Lock()
        # r156（ユーザー報告 2026-11-24「Perforce のステータスアイコンの更新が相当遅い」）:
        # 状態取得のワーカーを 1 本から複数に。1 本だと、遅いフォルダ（外付けドライブの
        # 読み込みで p4 が 12 秒の打ち切りまで待つ等）が 1 つあるだけで、その後ろに並んだ
        # 全フォルダのバッジが出るまで待たされていた（実機ログで 12 秒待ちが 70 回）。
        # 検出（detect）が終わるまでは状態取得を始めない（_ready）。
        self._workers = []
        self._started = False
        self._workers_lock = threading.Lock()
        self._ready = threading.Event()
        # r136: 自動更新の有効期限（秒）。0 なら従来どおり
        # «表示時に 1 回だけ、あとは手動更新»。
        self.ttl = 0.0

    def _enqueue(self, kind, arg, prio=0):
        # 積むのと起こすのは同じ鍵の中（終わる直前のスレッドに当たらないように）
        with self._workers_lock:
            self._queue.put((prio, next(self._queue_seq), kind, arg))
            if self._started:
                self._ensure_workers()

    def _ensure_workers(self):
        for i in range(len(self._workers), self.WORKERS):
            t = threading.Thread(target=self._loop, daemon=True,
                                 name="mfm-integrations" if i == 0 else "mfm-integrations-%d" % i)
            self._workers.append(t)
            t.start()

    def _on_action_report(self, ok: bool, label: str, msg: str):
        _ilog("action %s ok=%s: %s" % (label, ok, (msg or "").replace("\n", " | ")[:300]))
        try:
            self.action_finished.emit(bool(ok), str(label), str(msg or ""))
        except Exception as _e:
            _swallow(_e, "core/integrations/manager.py:72 _on_action_report")

    # ── 起動 ─────────────────────────────────────────────────────────────
    def start(self, enabled: bool = True, redetect: bool = False):
        """ワーカーを起こし、検出を **1 回だけ** 走らせる（r146）。

        BrowserPanel が作られるたび（エリアを足すたび）に呼ばれる。以前は
        そのたびに detect を積み直していたので、2 つ目のエリアを作った瞬間に
        各プロバイダの状態が捨てられ、Perforce は «既定のワークスペース以外が
        管理外» に戻っていた（ユーザー報告 2026-10-21）。検出は最初の 1 回、
        やり直しは redetect=True を明示した時だけ。"""
        self.enabled = bool(enabled)
        if not self.enabled:
            return
        with self._workers_lock:
            self._started = True
            self._ensure_workers()
        if redetect or not (self._detected or getattr(self, "_detect_queued", False)):
            self._detect_queued = True
            self._enqueue("detect", None)

    def _loop(self):
        while True:
            try:
                try:
                    _prio, _seq, kind, arg = self._queue.get(timeout=IDLE_SEC)
                except queue.Empty:
                    with self._workers_lock:
                        if self._queue.empty():
                            self._workers.remove(threading.current_thread())
                            return
                    continue
                if kind == "detect":
                    self._do_detect()
                elif kind == "status":
                    self._ready.wait(60.0)       # r156: 検出の後に始める
                    self._do_status(arg)
            except Exception as _e:
                _swallow(_e, "core/integrations/manager.py:94 _loop")

    def _do_detect(self):
        self._detect_queued = False
        try:
            for p in self.providers:
                try:
                    p.detect()
                except Exception as e:
                    p.available = False
                    _ilog("detect %s: 例外 %r" % (p.key, e))
                _ilog("detect %s: available=%s info=%r"
                      % (p.key, p.available, getattr(p, "info", None)))
        finally:
            # r156: 検出が途中で失敗しても、状態取得を待たせたままにしない
            self._detected = True
            self._ready.set()
        try:
            self.detected.emit()
        except Exception as _e:
            _swallow(_e, "core/integrations/manager.py:108 _do_detect")

    # ── 状態取得（ワーカー） ───────────────────────────────────────────────
    def _do_status(self, directory: str):
        key = norm(directory)
        try:
            eff = resolve_link_prefix(directory)
            found = []
            merged = {}
            # r72: まずプロバイダ（ワークスペースの root）だけ確定して公開する。
            # 従来は fetch_status（p4 fstat 等、数秒かかる）の完了後にしか
            # _dir_providers が埋まらず、表示直後の右クリックで Perforce
            # サブメニューが «1回目だけ出ない» 原因になっていた。
            for p in self.providers:
                if not p.available:
                    continue
                try:
                    root = p.root_for(eff)
                except Exception as e:
                    _ilog("root_for %s %r: 例外 %r" % (p.key, eff, e))
                    root = None
                if not root:
                    continue
                found.append((p, root, eff))
            with self._lock:
                self._dir_providers[key] = found
            for p, root, _e in found:
                try:
                    states = p.fetch_status(root, eff)
                except Exception as e:
                    p.note_failure("fetch_status 例外")
                    _ilog("fetch_status %s %r: 例外 %r" % (p.key, eff, e))
                    states = {}
                _ilog("status %s dir=%r root=%r entries=%d"
                      % (p.key, eff, root, len(states)))
                effn = norm(eff)
                for ep, st in states.items():
                    # 実体パス → 表示パス（同じ basename で対応付け）
                    if os.path.dirname(ep) != effn:
                        continue
                    disp = os.path.join(key, os.path.basename(ep))
                    # 複数プロバイダが重なる場合は VCS を優先（クラウドは補助）
                    if disp in merged and p.key == "cloud":
                        continue
                    merged[disp] = (p.key, st)
            with self._lock:
                # 古いエントリを掃除してから差し替え
                for k in [k for k in self._status if os.path.dirname(k) == key]:
                    self._status.pop(k, None)
                self._status.update(merged)
                self._dir_providers[key] = found
                self._dir_ts[key] = time.monotonic()
            _ilog("dir %r (実体 %r): providers=%s" % (
                directory, eff, [p.key for p, _r, _e in found] or "なし"))
        finally:
            with self._lock:
                self._pending.discard(key)
        try:
            self.status_updated.emit(directory)
        except Exception as _e:
            _swallow(_e, "core/integrations/manager.py:168 _do_status")

    # ── UIスレッド API ─────────────────────────────────────────────────────
    def set_ttl(self, seconds):
        """自動更新の有効期限を秒で設定する（r136）。0 で従来の手動更新のみ。"""
        try:
            self.ttl = max(0.0, float(seconds or 0))
        except (TypeError, ValueError):
            self.ttl = 0.0
        return self.ttl

    def is_stale(self, directory: str, max_age=None) -> bool:
        """取得済みの状態が «古い» か（r136）。未取得は常に True。"""
        key = norm(directory)
        with self._lock:
            ts = self._dir_ts.get(key)
        if ts is None:
            return True
        age = self.ttl if max_age is None else max_age
        if age <= 0:
            return False
        return (time.monotonic() - ts) >= age

    def request_status(self, directory: str, force: bool = False,
                       max_age=None):
        """表示中ディレクトリの状態取得をキューへ（重複は捨てる）。

        r136: 取得済みでも ttl（または max_age）を超えていたら取り直す。
        ttl=0 の時は従来どおり «表示時に 1 回だけ»。"""
        if not self.enabled or not directory:
            return
        key = norm(directory)
        with self._lock:
            if key in self._pending:
                return
            ts = self._dir_ts.get(key)
            if not force and ts is not None:
                age = self.ttl if max_age is None else max_age
                if age <= 0 or (time.monotonic() - ts) < age:
                    return
            self._pending.add(key)
            # 取得済みのものを期限切れで取り直すだけなら後回しでよい
            prio = 1 if (ts is not None and not force) else 0
        self._enqueue("status", directory, prio)

    def refresh(self, directory: str):
        """手動更新: プロバイダ側のキャッシュも破棄して再取得。"""
        key = norm(directory)
        # r125: 連続失敗で休んでいるプロバイダは «手動更新» で即座に復帰させる。
        # ユーザーが「🔄 連携状態を更新」を押すのは «今もう一度試して» の意思表示。
        # 休みが明けるまで何も起きないのでは、押した意味が無い。
        for p in self.providers:
            cc = getattr(p, "clear_cooldown", None)
            if callable(cc):
                try:
                    cc()
                except Exception as _e:
                    _swallow(_e, "core/integrations/manager.py refresh(clear_cooldown)")
        # r137: «このフォルダはどのワークスペースか» の判定結果も捨てる。
        # これを残すと、«管理外» と認識したフォルダは後からログインしても
        # 永遠に管理外のままになる（root_cache は否定結果も持つ）。
        for p in self.providers:
            inv_r = getattr(p, "invalidate_roots", None)
            if callable(inv_r):
                try:
                    inv_r()
                except Exception as _e:
                    _swallow(_e, "core/integrations/manager.py refresh(invalidate_roots)")
        with self._lock:
            self._dir_ts.pop(key, None)
            provs = list(self._dir_providers.get(key, []))
        for p, root, _eff in provs:
            inv = getattr(p, "invalidate_status", None)
            if callable(inv):
                try:
                    inv(root)
                except Exception as _e:
                    _swallow(_e, "core/integrations/manager.py:196 refresh")
        self.request_status(directory, force=True)

    def status_for(self, path: str):
        """(provider_key, state) or None。辞書参照のみ。"""
        if not self.enabled:
            return None
        return self._status.get(norm(path))

    def providers_for(self, directory: str):
        with self._lock:
            return list(self._dir_providers.get(norm(directory), []))

    def _resolve_providers_sync(self, dirs):
        """そのフォルダのプロバイダ（ワークスペース root）だけを同期で確定する。

        r146: fetch_status は呼ばない（遅いのはそちら）。root_for だけなら
        数ms で済むので、右クリックの中で待っても体感に出ない。
        «間に合わなかったフォルダのファイルが黙って落ちる» のを防ぐための道。"""
        for d in dirs or []:
            key = norm(d)
            with self._lock:
                if key in self._dir_providers:
                    continue
            try:
                eff = resolve_link_prefix(d)
            except Exception:
                eff = d
            found = []
            for p in self.providers:
                if not p.available:
                    continue
                try:
                    root = p.root_for(eff)
                except Exception as e:
                    _ilog("root_for(sync) %s %r: 例外 %r" % (p.key, eff, e))
                    root = None
                if root:
                    found.append((p, root, eff))
            with self._lock:
                # 状態（_status）はまだ空のまま。後からワーカーが埋める。
                self._dir_providers.setdefault(key, found)
            _ilog("actions_for dir=%r: 同期でプロバイダ確定 %s"
                  % (d, [p.key for p, _r, _e in found] or "なし"))

    def actions_for(self, paths):
        """右クリック用: [(provider_label, [(label, cb), ...], provider_key), ...]

        r142: 第 3 要素にプロバイダの key を添えた（メニューのアイコン用）。
        古い呼び出し側は 2 つだけ受け取るので壊れない。"""
        if not self.enabled or not paths:
            return []
        paths = [p for p in paths if p]
        # r72: 複数フォルダにまたがる選択（平坦ビュー）に対応する。従来は
        # paths[0] のフォルダだけでプロバイダを決め、他フォルダのファイルまで
        # その実体フォルダに basename で結合していた → 存在しないパスを p4 に
        # 渡して revert 等が失敗した。フォルダごとに実体パスへ変換し、
        # 同じ (プロバイダ, root) ごとに1グループにまとめる。
        dirs = []
        for x in paths:
            d = os.path.dirname(x)
            if d and d not in dirs:
                dirs.append(d)
        with self._lock:
            unknown = [d for d in dirs if norm(d) not in self._dir_providers]
        if unknown:
            # 未取得（表示直後など）: 取得を仕掛け、プロバイダ確定（root_for、
            # 数ms）だけ短時間待つ。状態（fstat 等）は待たない。これで
            # 「1回目の右クリックだけメニューが違う」を無くす（r72）。
            for d in unknown:
                _ilog("actions_for dir=%r: 未取得（request）" % d)
                self.request_status(d)
            deadline = time.monotonic() + 0.4
            while time.monotonic() < deadline:
                with self._lock:
                    if all(norm(d) in self._dir_providers for d in unknown):
                        break
                time.sleep(0.02)
            # r146（ユーザー報告 2026-10-13）:
            #   「平坦モードで複数選択でチェックアウトをした場合に、
            #     正常に実行されていなかった」
            # 状態取得はワーカー 1 本の直列なので、平坦ビューのように
            # フォルダが何十個もあると 0.4 秒では終わらない。ところが下の
            # グループ分けは «providers_for が空なら黙って捨てる» 作りで、
            # 間に合わなかったフォルダのファイルが **選択から静かに抜け落ち**、
            # 一部だけがチェックアウトされていた。
            # 間に合わなかった分はここで «プロバイダの確定だけ» 同期で行う。
            # fetch_status（p4 fstat、数秒）は走らせないので十分速い。
            self._resolve_providers_sync(
                [d for d in unknown if norm(d) not in self._dir_providers])
        groups = {}          # (provider.key, root) -> (provider, root, [eff_paths])
        order = []
        for x in paths:
            d = os.path.dirname(x)
            for p, root, eff_dir in self.providers_for(d):
                key = (p.key, norm(root))
                if key not in groups:
                    groups[key] = (p, root, [])
                    order.append(key)
                groups[key][2].append(os.path.join(eff_dir, os.path.basename(x)))
        out = []
        multi_root = {}
        for key in order:
            multi_root[key[0]] = multi_root.get(key[0], 0) + 1
        for key in order:
            p, root, eff_paths = groups[key]
            try:
                acts = p.actions(root, eff_paths)
            except Exception:
                acts = []
            if not acts:
                continue
            label = p.label
            icon_key = p.key
            if p.key == "cloud":
                svc = p.service_for(root)
                label = svc[0] if svc else label
                if label == "Google Drive":
                    from core.i18n import tr as _tr
                    label = _tr("Google ドライブ", "Google Drive")   # 純正の表記（2026-12-11）
                if svc:
                    icon_key = "cloud:" + svc[0]     # サービスごとの純正アイコン（2026-12-11）
            if multi_root.get(p.key, 0) > 1:
                # 同じプロバイダで別ワークスペースが混在 → root 名で区別
                label = "%s (%s)" % (label, os.path.basename(root.rstrip("/\\")) or root)
            out.append((label, acts, icon_key))
        return out

    def summary(self):
        return {p.key: (p.available, p.info) for p in self.providers}


_manager = None


def get_manager():
    global _manager
    if _manager is None:
        _manager = IntegrationManager()
    return _manager
