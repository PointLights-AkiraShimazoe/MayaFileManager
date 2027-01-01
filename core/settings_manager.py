"""
Settings Manager
================
Persists all application state as JSON under:
    ~/.maya_file_manager/
        settings.json          ← global settings
        state_global.json      ← global UI state (shared across all Maya versions)
        state_maya_<ver>.json  ← per-Maya-version UI state

Design goals
------------
* All reads return safe defaults so callers never get KeyError.
* Global state is the source of truth unless a Maya-version override exists.
* Observers (callbacks) can be registered to react to specific key changes.
"""
from core.diag import swallow as _swallow  # r112

import json
import os
import copy
import copy as _copy   # r126: 保存時のスナップショット用
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.side_lane import Lane

SAVE_WAIT_SEC = 1.0          # 保存が終わるのを画面が待つ上限（普段は数ミリ秒で終わる）

# ---------------------------------------------------------------------------
# Default values
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS: Dict[str, Any] = {
    # --- General ---
    "app_version": "1.0.0",
    "theme": "dark",                       # "dark" | "light"
    "language": "ja",
    "ui_language": "system",               # "system" | "ja" | "en"（core/i18n.py）
    "ui_scale_percent": 100,               # 75 | 85 | 100 | 115 | 125 | 150（core/ui_scale.py）

    # --- File Browser ---
    "column_max_depth": 4,                 # Max columns in column view
    "column_auto_width": True,             # Auto-fit column width to content
    # r120: カラムのスライドアニメーション。切ると «クリックした瞬間に出る»。
    # 滑らかさと引き換えに、スライド中の再描画コストがまるごと無くなる。
    "column_slide_animation": True,
    # r146（ユーザー指示 2026-10-26）: 既定は «クリック＝何もしない／
    # D&D＝開く»。値は "open" | "import" | "reference" | "none"
    # （旧 "preview" は "open" として扱う）。呼び出し側の get の第 2 引数も
    # これに揃えること（test_default_actions が見張る）。
    "single_click_action": "none",
    "dnd_action": "open",
    "double_click_action": "open",
    "show_hidden_files": False,
    "thumbnail_size": 128,                 # px
    # カラムの表示サイズ（ヘッダの表示切替ボタンにマウスオーバーで出るスライダー。r85）
    "column_icon_size_list": 16,           # リスト表示のアイコン px
    "column_icon_size_thumb": 96,          # サムネイル表示のセル px
    "thumbnail_cache_size": 256,           # number of cached thumbnails
    "sort_by": "name",                     # "name" | "type" | "timestamp"
    "sort_order": "asc",                   # "asc" | "desc"
    "filter_string": "",
    "file_extensions_visible": [".ma", ".mb", ".fbx", ".obj", ".abc", ".usd"],

    # --- History ---
    "history_max_count": 50,
    "maya_standby": False,                 # Maya の裏起動（core/standby.py）
    "history_per_maya": False,             # False = shared across all Maya versions

    # --- Bookmarks ---
    "bookmarks_per_maya": False,           # False = shared across all Maya versions

    # --- Quick-nav presets ---
    "quick_nav_preset": "default",         # active preset name

    # --- Auto-naming ---
    "auto_naming_enabled": True,
    "auto_naming_config_path": "",

    # --- Maya launch ---
    "last_maya_version": "",
    "maya_launch_args": [],

    # --- Reference presets ---
    "reference_preset_active": "",

    # --- Window geometry ---
    "window_geometry": None,
    "window_state": None,
    "splitter_sizes": {},
}

DEFAULT_GLOBAL_STATE: Dict[str, Any] = {
    "current_directory": "",
    "history": [],
    "bookmarks": [],
    "quick_nav_presets": {
        "default": []
    },
    "reference_presets": {},
    "auto_naming_rules": {},
    # {プリセット名: {"enabled": bool, "rules": {...}}}（r119）
    "auto_naming_by_preset": {},
    # Maya 起動プロファイル（r119）: 同一バージョンの引数違いを並べられる
    "maya_launch_profiles": [],
    "drive_history": [],
}


# ---------------------------------------------------------------------------
# SettingsManager
# ---------------------------------------------------------------------------

class SettingsManager:
    """
    Central settings hub. Instantiate once and share across the application.

    Usage
    -----
        mgr = SettingsManager()
        mgr.set("column_max_depth", 5)
        depth = mgr.get("column_max_depth")      # → 5
        mgr.set_state("history", [...])           # writes to active state file
    """

    def __init__(self, maya_version: Optional[str] = None):
        self._maya_version: Optional[str] = maya_version
        self._root = self._resolve_root()
        self._root.mkdir(parents=True, exist_ok=True)

        self._settings: Dict[str, Any] = {}
        self._global_state: Dict[str, Any] = {}
        self._version_state: Dict[str, Any] = {}

        self._observers: Dict[str, List[Callable]] = {}
        self._lane = Lane("mfm-save")
        self._io_lock = threading.Lock()
        self._want: Dict[str, Any] = {}        # これから書く分（ファイルごとに最新の 1 つ）
        self._done: List[Any] = []             # 書き終えて、まだ取り込んでいない分

        self.load()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_root() -> Path:
        # テスト等で本番設定を汚さないための退避先（r63）。tests/offscreen/_common.py
        # が一時フォルダを指定する。未指定なら従来どおり ~/.maya_file_manager。
        import os
        override = os.environ.get("MFM_SETTINGS_ROOT")
        if override:
            return Path(override)
        home = Path.home()
        return home / ".maya_file_manager"

    def _backup_daily(self):
        """settings.json を «1日1回» backups/ へ退避（14世代）。
        誤上書き（テストが本番設定へ書いた事故、r63）からの復旧点にする。"""
        import datetime, shutil
        try:
            src = self._settings_path()
            if not src.exists():
                return
            bdir = self._root / "backups"
            bdir.mkdir(exist_ok=True)
            today = datetime.date.today().strftime("%Y%m%d")
            dst = bdir / f"settings_{today}.json"
            if dst.exists():
                return
            shutil.copy2(str(src), str(dst))
            olds = sorted(bdir.glob("settings_*.json"))
            for p in olds[:-14]:
                try:
                    p.unlink()
                except OSError:
                    pass
        except Exception as _e:
            _swallow(_e, "core/settings_manager.py:154 _backup_daily")

    def _settings_path(self) -> Path:
        return self._root / "settings.json"

    def _global_state_path(self) -> Path:
        return self._root / "state_global.json"

    def _version_state_path(self, version: str) -> Path:
        return self._root / f"state_maya_{version}.json"

    # ------------------------------------------------------------------
    # Load / Save
    # ------------------------------------------------------------------

    def load(self):
        """Load all JSON files. Missing keys get safe defaults."""
        self._settings = self._load_json(self._settings_path(), DEFAULT_SETTINGS)
        self._global_state = self._load_json(self._global_state_path(), DEFAULT_GLOBAL_STATE)
        if self._maya_version:
            self._version_state = self._load_json(
                self._version_state_path(self._maya_version), {}
            )
        # r126: «読み込んだ時の中身» を控える（下の _save_merged で使う）。
        self._snapshot = {
            "settings": _copy.deepcopy(self._settings),
            "global": _copy.deepcopy(self._global_state),
            "version": _copy.deepcopy(self._version_state),
        }

    # ------------------------------------------------------------------
    # r126: **保存は «自分が変えた分だけ» を書く。**
    #
    # 従来は起動時に読んだ内容を丸ごと上書きしていた。マネージャーを 2 つ
    # 開く（スタンドアロン ＋ Maya 内パネル、など）と、後から保存した側が
    # «自分の起動時のスナップショット» で相手の変更を巻き戻す。実験で確認:
    #   A がプリセットを 2 件に増やす → B が無関係な設定を 1 つ変えて保存
    #   → ディスク上のプリセットは 1 件に戻る
    # 2026-09-11 に «プリセットが消えた» 事故が起きているのも同じ形。
    # 保存のたびにディスクを読み直し、«スナップショットと違う＝自分が
    # 変えたキー» だけを載せて書く。
    # ------------------------------------------------------------------
    # 2027-01-01: 読み直しと書き込みは画面のスレッドで行わない。普段は終わるまで少し待つので、これまでと
    # 同じに «保存した後» へ進む。ディスクが返らない時は待たずに戻り、書き込みは返り次第に続く。その間の
    # 変更は、待っている 1 回にまとめる（最後の中身だけを書けばよい）。
    def _parts(self, state):
        out = [("settings", self._settings_path(), self._settings, DEFAULT_SETTINGS)]
        if state:
            out.append(("global", self._global_state_path(), self._global_state, DEFAULT_GLOBAL_STATE))
            if self._maya_version:
                out.append(("version", self._version_state_path(self._maya_version), self._version_state, {}))
        return out

    def _save_parts(self, state):
        self._adopt()
        with self._io_lock:
            for name, path, current, defaults in self._parts(state):
                self._want[str(path)] = (name, path, _copy.deepcopy(current), defaults)
        if self._lane.waiting():
            return                             # 止まっている。待っている 1 回が、最後の中身を書く
        done, _v = self._lane.run(self._write_wanted, SAVE_WAIT_SEC)
        if done:
            self._adopt()

    def _write_wanted(self):
        """車線のスレッドで。頼まれている分を、ディスクの今の中身に合わせて書く。"""
        self._backup_daily()
        with self._io_lock:
            jobs, self._want = list(self._want.items()), {}
        for key, (name, path, mine, defaults) in jobs:
            with self._io_lock:
                snap = self._snapshot.get(name) or {}
            merged = self._merge(self._load_json(path, defaults), mine, snap)
            if not self._save_json(path, merged):
                continue                       # 書けなかった分は «自分が変えた» まま残り、次の保存で書く
            with self._io_lock:
                if name != "version" or path == self._version_path_now():
                    self._snapshot[name] = mine
                    self._done.append((name, mine, merged))

    def _version_path_now(self):
        return self._version_state_path(self._maya_version) if self._maya_version else None

    @staticmethod
    def _merge(disk: Dict, mine: Dict, snap: Dict) -> Dict:
        merged = dict(disk)
        for k, v in mine.items():
            if k not in snap or snap[k] != v:
                merged[k] = v            # 自分が変えたキー
        for k in list(merged):
            # 自分が «消した» キーも反映する（相手が足したキーは残す）
            if k in snap and k not in mine:
                merged.pop(k, None)
        return merged

    def _adopt(self):
        """書き終えた中身のうち、別のマネージャーが変えた分を自分にも取り込む。

        書いている間に自分が変えたキーには触らない。"""
        none = object()
        with self._io_lock:
            done, self._done = self._done, []
            for name, mine, merged in done:
                current = {"settings": self._settings, "global": self._global_state,
                           "version": self._version_state}[name]
                snap = dict(self._snapshot.get(name) or {})
                for k in set(mine) | set(merged):
                    was, now = mine.get(k, none), merged.get(k, none)
                    if was is now or was == now or current.get(k, none) != was:
                        continue
                    if now is none:
                        current.pop(k, None)
                        snap.pop(k, None)
                    else:
                        current[k] = now
                        snap[k] = _copy.deepcopy(now)
                self._snapshot[name] = snap

    def flush(self, wait: float = 3.0) -> bool:
        """頼んだ保存が書き終わるまで待つ（終了の前）。"""
        return self._lane.flush(wait)

    def save(self):
        """Persist all state to disk."""
        self._save_parts(True)

    def save_settings_only(self):
        self._save_parts(False)

    # ------------------------------------------------------------------
    # Settings (preferences)
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Read a setting value. Falls back to DEFAULT_SETTINGS, then `default`."""
        if key in self._settings:
            return self._settings[key]
        if key in DEFAULT_SETTINGS:
            return DEFAULT_SETTINGS[key]
        return default

    def set(self, key: str, value: Any, save: bool = True):
        """Write a setting value and optionally persist immediately."""
        old_value = self._settings.get(key)
        self._settings[key] = value
        if save:
            self.save_settings_only()
        if old_value != value:
            self._notify(key, value)

    # ------------------------------------------------------------------
    # State (runtime state, per-feature keys)
    # ------------------------------------------------------------------

    def get_state(self, key: str, default: Any = None) -> Any:
        """
        Read state from the active state store.
        If a Maya-version override exists, it takes priority over global state.
        """
        # Per-version override?
        if self._maya_version and key in self._version_state:
            return self._version_state[key]
        # Global
        if key in self._global_state:
            return self._global_state[key]
        # Default schema
        if key in DEFAULT_GLOBAL_STATE:
            return copy.deepcopy(DEFAULT_GLOBAL_STATE[key])
        return default

    def set_state(self, key: str, value: Any,
                  maya_version_only: bool = False,
                  save: bool = True):
        """
        Write state.

        Parameters
        ----------
        maya_version_only : bool
            If True and a Maya version is active, write only to the version
            state (not global), so other versions are unaffected.
        """
        if maya_version_only and self._maya_version:
            self._version_state[key] = value
        else:
            self._global_state[key] = value
            # Clear the per-version override so global takes effect everywhere
            if self._maya_version and key in self._version_state:
                del self._version_state[key]

        if save:
            self.save()
        self._notify(key, value)

    def set_maya_version(self, version: Optional[str]):
        """Switch active Maya version context (reloads version state)."""
        self._adopt()
        self._maya_version = version
        if version:
            self._version_state = self._load_json(
                self._version_state_path(version), {}
            )
        else:
            self._version_state = {}

    def get_active_maya_version(self) -> Optional[str]:
        return self._maya_version

    # ------------------------------------------------------------------
    # Convenience state accessors
    # ------------------------------------------------------------------

    # ── History ─────────────────────────────────────────────────────────

    def get_history(self) -> List[str]:
        per_maya = self.get("history_per_maya")
        key = "history"
        if per_maya and self._maya_version:
            return self._version_state.get(key, [])
        return self._global_state.get(key, [])

    def add_to_history(self, path: str):
        per_maya = self.get("history_per_maya")
        key = "history"
        max_count = self.get("history_max_count", 50)

        history = self.get_history()
        if path in history:
            history.remove(path)
        history.insert(0, path)
        history = history[:max_count]

        if per_maya and self._maya_version:
            self._version_state[key] = history
        else:
            self._global_state[key] = history
        self.save()

    def clear_history(self):
        per_maya = self.get("history_per_maya")
        key = "history"
        if per_maya and self._maya_version:
            self._version_state[key] = []
        else:
            self._global_state[key] = []
        self.save()

    # ── Bookmarks ────────────────────────────────────────────────────────

    def get_bookmarks(self) -> List[Dict]:
        per_maya = self.get("bookmarks_per_maya")
        key = "bookmarks"
        if per_maya and self._maya_version:
            return self._version_state.get(key, [])
        return self._global_state.get(key, [])

    def save_bookmarks(self, bookmarks: List[Dict]):
        per_maya = self.get("bookmarks_per_maya")
        key = "bookmarks"
        if per_maya and self._maya_version:
            self._version_state[key] = bookmarks
        else:
            self._global_state[key] = bookmarks
        self.save()

    # ── Quick-nav presets ────────────────────────────────────────────────

    def get_quick_nav_presets(self) -> Dict[str, List[Dict]]:
        return self._global_state.get("quick_nav_presets", {"default": []})

    def get_active_quick_nav(self) -> List[Dict]:
        preset_name = self.get("quick_nav_preset", "default")
        presets = self.get_quick_nav_presets()
        return presets.get(preset_name, [])

    def save_quick_nav_presets(self, presets: Dict[str, List[Dict]]):
        self._global_state["quick_nav_presets"] = presets
        self.save()

    # ── Maya launch profiles（r119）──────────────────────────────────────
    # [{"id","version","label","args"}, ...]
    # 同じバージョンを複数行置ける（引数違いを使い分けるため）。
    # 空なら «検出されたバージョンそのまま» ＋ 共通引数で動く（従来どおり）。

    def get_maya_launch_profiles(self):
        v = self._global_state.get("maya_launch_profiles", [])
        return [dict(x) for x in v if isinstance(x, dict) and x.get("version")]

    def save_maya_launch_profiles(self, profiles):
        # r146: env / wrapper を追加（ユーザー指示 2026-10-13）。
        #   env     … 起動時に足す環境変数（KEY=VALUE を改行か ; 区切り）。
        #             MAYA_UI_LANGUAGE のように «起動前に決まっているべき» もの
        #             は引数では渡せないため。
        #   wrapper … maya.exe の代わりに走らせる .bat / .exe。
        #             既存の run.bat 資産をそのまま使えるようにする。
        self._global_state["maya_launch_profiles"] = [
            {"id": str(p.get("id") or ""), "version": str(p.get("version") or ""),
             "label": str(p.get("label") or ""), "args": str(p.get("args") or ""),
             "env": str(p.get("env") or ""), "wrapper": str(p.get("wrapper") or "")}
            for p in (profiles or []) if p.get("version")]
        self.save()

    # ── Reference presets ────────────────────────────────────────────────

    def get_reference_presets(self) -> Dict[str, Any]:
        return self._global_state.get("reference_presets", {})

    def save_reference_presets(self, presets: Dict[str, Any]):
        self._global_state["reference_presets"] = presets
        self.save()

    # ── Auto-naming rules ────────────────────────────────────────────────

    # 自動命名は «プリセット毎» に持てる（r119、ユーザー指示）。
    # 既存の auto_naming_rules / auto_naming_enabled は «共通» として残し、
    # プリセットに設定が無い時のフォールバックにする（移行なしで動く）。

    @staticmethod
    def _rules_as_list(rules):
        """保存形式（辞書 {root: rule} ／ 一覧 [{root, ...}]）を [(root, rule)] に揃える。

        r146（ユーザー報告 2026-10-16「プリセットを保存しても増やした分が
        保存されていなかった」）: 以前は root をキーにした辞書だったので、
        **同じルートに 2 本目の規則を足すと 1 本目を上書き** していた。
        一覧で持てば同じルートに何本でも置ける（対象階層が違えば別の規則）。
        古い辞書形式もそのまま読める。"""
        out = []
        if isinstance(rules, dict):
            for root, rule in rules.items():
                if isinstance(rule, dict):
                    out.append((root, dict(rule)))
        elif isinstance(rules, (list, tuple)):
            for item in rules:
                if isinstance(item, dict) and "root" in item:
                    rule = dict(item)
                    root = rule.pop("root", "")
                    out.append((root, rule))
                elif isinstance(item, (list, tuple)) and len(item) == 2 \
                        and isinstance(item[1], dict):
                    out.append((item[0], dict(item[1])))
        return out

    def get_auto_naming_rule_list(self, preset: str = None):
        """自動命名ルールを [(root, rule), ...] の順序付き一覧で返す（r146）。
        同じルートの規則が複数あってもそのまま返す。"""
        if preset:
            per = self._global_state.get("auto_naming_by_preset", {})
            entry = per.get(preset)
            if isinstance(entry, dict) and "rules" in entry:
                return self._rules_as_list(entry.get("rules") or [])
        return self._rules_as_list(self._global_state.get("auto_naming_rules", {}))

    def get_auto_naming_rules(self, preset: str = None) -> Dict[str, Any]:
        """自動命名ルール（互換用の辞書 {root: rule}）。preset 指定時はその
        プリセットの設定、無ければ共通設定。同じルートが複数ある時は
        後のものが残る。全部欲しい時は get_auto_naming_rule_list()。"""
        out = {}
        for root, rule in self.get_auto_naming_rule_list(preset):
            out[root] = rule
        return out

    def get_auto_naming_enabled(self, preset: str = None) -> bool:
        """プリセットの自動命名が有効か。自前の設定が無ければ True
        （r146: 全体のキルスイッチは廃止した。設定ファイルに残っている
        auto_naming_enabled は読まない）。"""
        if preset:
            per = self._global_state.get("auto_naming_by_preset", {})
            entry = per.get(preset)
            if isinstance(entry, dict) and "enabled" in entry:
                return bool(entry.get("enabled"))
        return True

    def has_auto_naming_for_preset(self, preset: str) -> bool:
        """そのプリセットが «自前の» 自動命名設定を持っているか。"""
        per = self._global_state.get("auto_naming_by_preset", {})
        return isinstance(per.get(preset), dict)

    def save_auto_naming_for_preset(self, preset: str, rules: Dict[str, Any],
                                    enabled: bool = True):
        if not preset:
            return
        per = dict(self._global_state.get("auto_naming_by_preset", {}))
        # r146: 一覧形式で保存（同じルートの規則を何本でも持てる）
        items = [dict(rule, root=root) for root, rule in self._rules_as_list(rules or [])]
        per[preset] = {"enabled": bool(enabled), "rules": items}
        self._global_state["auto_naming_by_preset"] = per
        self.save()

    def clear_auto_naming_for_preset(self, preset: str):
        """そのプリセット専用の設定を捨て、共通設定に従わせる。"""
        per = dict(self._global_state.get("auto_naming_by_preset", {}))
        if per.pop(preset, None) is not None:
            self._global_state["auto_naming_by_preset"] = per
            self.save()

    # ── 無いプラグインの記述をどうするか（プリセット毎、r158）────────────────
    # {プリセット名: {プラグイン名の小文字: {"name": 表示名, "remove": bool}}}
    STALE_KEY = "stale_plugins_by_preset"

    def get_stale_rules(self, preset: str) -> Dict[str, Any]:
        per = self._global_state.get(self.STALE_KEY, {}) or {}
        return dict(per.get(preset or "default", {}) or {})

    def save_stale_rules(self, preset: str, rules: Dict[str, Any]):
        per = dict(self._global_state.get(self.STALE_KEY, {}) or {})
        if rules:
            per[preset or "default"] = dict(rules)
        else:
            per.pop(preset or "default", None)
        self._global_state[self.STALE_KEY] = per
        self.save()

    def rename_stale_preset(self, old_name: str, new_name: str):
        per = dict(self._global_state.get(self.STALE_KEY, {}) or {})
        if old_name in per and old_name != new_name:
            per[new_name] = per.pop(old_name)
            self._global_state[self.STALE_KEY] = per
            self.save()

    def rename_auto_naming_preset(self, old_name: str, new_name: str):
        per = dict(self._global_state.get("auto_naming_by_preset", {}))
        if old_name in per and old_name != new_name:
            per[new_name] = per.pop(old_name)
            self._global_state["auto_naming_by_preset"] = per
            self.save()

    def get_active_auto_naming(self):
        """いま選ばれているプリセットの自動命名 (enabled, rules)。"""
        name = self.get("quick_nav_preset", "default")
        return (self.get_auto_naming_enabled(name),
                self.get_auto_naming_rules(name))

    def resolve_auto_name_rule(self, directory: str):
        """そのフォルダに効く自動命名ルールを **全プリセット横断** で探す。

        r139（ユーザー指示 2026-10-08）:
          規則は «フォルダに付くもの»。他のプリセットに入れてあっても、
          そのディレクトリへ保存するなら反応する。
        r140: ルールは「ルート + 対象階層 + ファイル名 + ver 設定」の階層型。
          **ルート以下ならどこでも、では無い**。対象階層と同じ深さで、
          各段がパターンに合うフォルダだけが対象。

        返り値: (ルール, 変数の辞書, 出所のプリセット名)。
        無ければ (None, {}, "")。
        """
        from core import auto_name as _an
        if not directory:
            return None, {}, ""
        # r146（ユーザー指示 2026-10-16）: 全体のキルスイッチは廃止。
        # 有効／無効はプリセットごとの設定だけで決める。
        cur = self.get("quick_nav_preset", "default")
        per = self._global_state.get("auto_naming_by_preset", {}) or {}
        cands = []

        def _add(rules, enabled, source, prio):
            if not enabled or not rules:
                return
            for root, rule in self._rules_as_list(rules):
                if not root or not _an.is_hier_rule(rule):
                    continue
                values = _an.match_levels(root, directory,
                                          rule.get("levels", ""))
                if values is None:
                    continue
                depth = len(os.path.normcase(os.path.normpath(root)))
                cands.append((depth, prio, rule, values, source))

        for name, entry in per.items():
            if not isinstance(entry, dict):
                continue
            _add(entry.get("rules") or {}, entry.get("enabled", True), name,
                 2 if name == cur else 1)
        if not cands:
            return None, {}, ""
        # より深い（具体的な）ルートが勝ち、同じなら今選んでいるプリセットが勝つ
        cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return cands[0][2], cands[0][3], cands[0][4]

    def save_auto_naming_rules(self, rules: Dict[str, Any]):
        """共通（プリセット指定の無い）ルール。"""
        self._global_state["auto_naming_rules"] = rules
        self.save()

    # ------------------------------------------------------------------
    # Observer / reactive pattern
    # ------------------------------------------------------------------

    def register_observer(self, key: str, callback: Callable[[Any], None]):
        """Register a callback invoked when `key` changes value."""
        self._observers.setdefault(key, []).append(callback)

    def unregister_observer(self, key: str, callback: Callable[[Any], None]):
        if key in self._observers:
            try:
                self._observers[key].remove(callback)
            except ValueError:
                pass

    def _notify(self, key: str, value: Any):
        for cb in self._observers.get(key, []):
            try:
                cb(value)
            except Exception as e:
                print(f"[SettingsManager] Observer error for '{key}': {e}")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _load_json(path: Path, defaults: Dict) -> Dict:
        result = copy.deepcopy(defaults)
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                result.update(loaded)
            except (json.JSONDecodeError, OSError) as e:
                print(f"[SettingsManager] Could not load {path}: {e}")
        return result

    @staticmethod
    def _save_json(path: Path, data: Dict) -> bool:
        """r126: **アトミックに置き換える。**

        従来は open(path, "w") で直接書いていた。書いている最中に別の
        マネージャーが読むと «途中まで書かれた JSON» を読み、
        JSONDecodeError → 既定値に戻る＝設定が全部消える。
        一時ファイルへ書き切ってから os.replace で差し替える。"""
        try:
            tmp = str(path) + ".tmp%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, str(path))
            return True
        except OSError as e:
            print(f"[SettingsManager] Could not save {path}: {e}")
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False

    # ------------------------------------------------------------------
    # Debug
    # ------------------------------------------------------------------

    def dump(self):
        """Print current state summary (debug)."""
        print("=== SettingsManager dump ===")
        print(f"  Maya version : {self._maya_version}")
        print(f"  Root         : {self._root}")
        print(f"  Settings keys: {list(self._settings.keys())}")
        print(f"  Global state keys: {list(self._global_state.keys())}")
        print(f"  Version state keys: {list(self._version_state.keys())}")
