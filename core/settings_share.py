# -*- coding: utf-8 -*-
"""設定の書き出し／読み込み（チームへの配布）と、メイン設定の複数保持（r147）。

ユーザー指示 2026-11-30:
  「ファイルのエクスポートをファイルメニューから出せる様にしましょう。
    Export でメインか、プリセットファイル(複数可)を選択でき、それをシェアして
    他ユーザーはインポートするという仕組みが良いと思います。
    インポートの際は、メインはプリファレンスを複数持てる様にしておいて、
    デフォルトをもっておいて、別名で保存か任意のプリファレンスに上書きか、
    プリセットファイルについては、各プリセットをどのプリセットに対して
    インポートするかを UI で用意してください。」

用語
  メイン     … 設定の «好み» の部分（SHARE_KEYS）＋ 共通の自動命名 ＋
               リファレンスプリセット。その PC だけの値（窓の位置・最後にいた
               場所・Maya の場所や起動引数・ポート番号など）は含めない
  プリセット … Preset バーのプリセット（ボタンの並び）＋ そのプリセットの自動命名 ＋
               無いプラグインの記述の扱い（r158）
  プロファイル … メインを名前付きで複数持ったもの。«default» は必ずある

共有ファイル（*.mfmshare、UTF-8 の JSON）
  {"format": "mfm-share", "version": 1, "app": "0.9.32",
   "main": {"settings": {...}, "auto_naming_rules": ..., "reference_presets": {...}},
   "presets": {"名前": {"items": [...], "naming": {"enabled": bool, "rules": [...]}}}}
"""
import copy
import json
import os
import re

FORMAT = "mfm-share"
FORMAT_VERSION = 1
EXT = ".mfmshare"
DEFAULT_PROFILE = "default"

# 配る値（«好み» の設定）。窓の位置・最後にいた場所・Maya の場所や起動引数・
# ポート番号のような «その PC／その時の状態» は入れない。
# 一覧に無い（新しく足された）キーは配らない側に倒す（PC 固有の値が漏れない）。
SHARE_KEYS = frozenset({
    "theme", "language", "ui_language",
    "column_max_depth", "column_auto_width", "column_slide_animation",
    "single_click_action", "dnd_action", "double_click_action",
    "show_hidden_files", "thumbnail_size", "thumbnail_cache_size",
    "column_icon_size_list", "column_icon_size_thumb",
    "sort_by", "sort_order", "filter_string", "file_extensions_visible",
    "history_max_count", "history_per_maya", "bookmarks_per_maya",
    "auto_naming_enabled", "restore_last_path", "quick_nav_link_areas",
    "flat_recursive", "flat_view_mode", "area_view_mode", "dcc_target",
    "save_options", "integrations_enabled",
    "user_context_menus",          # 右クリック › ユーザー（2026-12-16）
})


class ShareError(Exception):
    pass


# ── メイン ───────────────────────────────────────────────────────
def snapshot_main(sm):
    """今のメイン設定を辞書で返す（PC 固有の値は除く）。"""
    settings = {k: copy.deepcopy(v) for k, v in sm._settings.items()
                if k in SHARE_KEYS}
    gs = sm._global_state
    return {
        "settings": settings,
        "auto_naming_rules": copy.deepcopy(gs.get("auto_naming_rules", {})),
        "reference_presets": copy.deepcopy(gs.get("reference_presets", {})),
    }


def apply_main(sm, main):
    """メイン設定を当てる（PC 固有の値は触らない）。保存まで行う。"""
    if not isinstance(main, dict):
        raise ShareError("main is not an object")
    from core.settings_manager import DEFAULT_SETTINGS
    incoming = main.get("settings") or {}
    for k in SHARE_KEYS:
        if k in incoming:
            sm._settings[k] = copy.deepcopy(incoming[k])
        elif k in DEFAULT_SETTINGS:      # 元の設定に無い値は既定へ戻す
            sm._settings[k] = copy.deepcopy(DEFAULT_SETTINGS[k])
    if "auto_naming_rules" in main:
        sm._global_state["auto_naming_rules"] = copy.deepcopy(main["auto_naming_rules"])
    if "reference_presets" in main:
        sm._global_state["reference_presets"] = copy.deepcopy(main["reference_presets"])
    sm.save()


# ── プリセット ───────────────────────────────────────────────────
def preset_names(sm):
    return list(sm.get_quick_nav_presets().keys())


def snapshot_preset(sm, name):
    items = sm.get_quick_nav_presets().get(name)
    if items is None:
        raise ShareError("no such preset: %s" % name)
    naming = sm._global_state.get("auto_naming_by_preset", {}).get(name)
    out = {"items": copy.deepcopy(items), "naming": copy.deepcopy(naming)}
    stale = sm.get_stale_rules(name) if hasattr(sm, "get_stale_rules") else {}
    if stale:
        out["stale_plugins"] = copy.deepcopy(stale)      # r158: 無いプラグインの扱い
    return out


def apply_presets(sm, incoming, mapping):
    """incoming {名前: {items, naming}} を mapping {名前: 行き先} に従って入れる。

    行き先が None／空 のものは読み込まない。既存の名前なら上書き、無ければ追加。
    戻り値: [(元の名前, 行き先, "overwrite"|"new")]"""
    presets = dict(sm.get_quick_nav_presets())
    per = dict(sm._global_state.get("auto_naming_by_preset", {}))
    done = []
    for src, dst in mapping.items():
        dst = (dst or "").strip()
        if not dst or src not in incoming:
            continue
        data = incoming[src] or {}
        kind = "overwrite" if dst in presets else "new"
        presets[dst] = copy.deepcopy(data.get("items") or [])
        if data.get("naming") is not None:
            per[dst] = copy.deepcopy(data["naming"])
        else:
            per.pop(dst, None)
        if hasattr(sm, "save_stale_rules"):
            sp_per = dict(sm._global_state.get(sm.STALE_KEY, {}) or {})
            if data.get("stale_plugins"):
                sp_per[dst] = copy.deepcopy(data["stale_plugins"])
            else:
                sp_per.pop(dst, None)
            sm._global_state[sm.STALE_KEY] = sp_per
        done.append((src, dst, kind))
    if done:
        sm._global_state["auto_naming_by_preset"] = per
        sm.save_quick_nav_presets(presets)   # save() まで行う
        sm.save()
    return done


# ── 共有ファイル ─────────────────────────────────────────────────
def build_share(sm, include_main=False, presets=()):
    from core.version import __version__
    data = {"format": FORMAT, "version": FORMAT_VERSION, "app": __version__}
    if include_main:
        data["main"] = snapshot_main(sm)
    if presets:
        data["presets"] = {n: snapshot_preset(sm, n) for n in presets}
    if "main" not in data and "presets" not in data:
        raise ShareError("nothing selected")
    return data


def write_share(path, data):
    if not path.lower().endswith(EXT):
        path += EXT
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def read_share(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ShareError(str(e))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ShareError("not a Maya File Manager share file")
    if int(data.get("version", 0) or 0) > FORMAT_VERSION:
        raise ShareError("made by a newer version (%s)" % data.get("app", "?"))
    if not isinstance(data.get("presets", {}), dict):
        raise ShareError("broken presets")
    if "main" in data and not isinstance(data["main"], dict):
        raise ShareError("broken main")
    return data


# ── プロファイル（メインを複数持つ）──────────────────────────────
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def valid_profile_name(name):
    name = (name or "").strip()
    return bool(name) and not _BAD.search(name) and name not in (".", "..")


class ProfileStore:
    """<設定フォルダ>/profiles/<名前>.json にメインを置く。"""

    def __init__(self, sm):
        self._sm = sm
        self._dir = os.path.join(str(sm._root), "profiles")

    def _path(self, name):
        return os.path.join(self._dir, name + ".json")

    def active(self):
        return self._sm.get("settings_profile", DEFAULT_PROFILE) or DEFAULT_PROFILE

    def names(self):
        out = []
        try:
            for fn in os.listdir(self._dir):
                if fn.lower().endswith(".json"):
                    out.append(fn[:-5])
        except OSError:
            pass
        for must in (DEFAULT_PROFILE, self.active()):
            if must not in out:
                out.append(must)
        return [DEFAULT_PROFILE] + sorted(n for n in set(out) if n != DEFAULT_PROFILE)

    def exists(self, name):
        return name in self.names()

    def load(self, name):
        if name == self.active():
            return snapshot_main(self._sm)
        try:
            with open(self._path(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            raise ShareError(str(e))

    def save(self, name, main):
        if not valid_profile_name(name):
            raise ShareError("bad name: %r" % name)
        os.makedirs(self._dir, exist_ok=True)
        tmp = self._path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(main, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._path(name))
        if name == self.active():
            apply_main(self._sm, main)

    def save_current(self):
        """今の設定を今のプロファイルへ書き戻す（切り替え前に呼ぶ）。"""
        name = self.active()
        os.makedirs(self._dir, exist_ok=True)
        with open(self._path(name), "w", encoding="utf-8") as f:
            json.dump(snapshot_main(self._sm), f, ensure_ascii=False, indent=2)

    def switch(self, name):
        """name へ切り替える。今の設定は今のプロファイルへ残してから当てる。"""
        if name == self.active():
            return False
        main = self.load(name)
        self.save_current()
        apply_main(self._sm, main)
        self._sm.set("settings_profile", name)
        return True

    def delete(self, name):
        if name in (DEFAULT_PROFILE, self.active()):
            raise ShareError("cannot delete %s" % name)
        try:
            os.remove(self._path(name))
        except OSError as e:
            raise ShareError(str(e))
