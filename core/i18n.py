"""
i18n — UI表示言語（日本語 / English）
=====================================

方針:
- 文字列カタログは持たず、呼び出し側で `tr("日本語", "English")` と両言語を
  併記する（可読性と追加コストを最小にする軽量方式）。
- 言語モードは設定キー "ui_language"（全ツール共通の値。2026-12-26）:
    "system" … 既定。Maya の中では Maya の表示言語、外では OS の言語。
               日本語以外はすべて English。
    "ja"     … 常に日本語
    "en"     … 常に English
  以前の "auto" などは normalize() が "system" と読み替える（設定は書き換えない）。
- 切替は «今すぐ»。MainWindow._relaunch_ui が窓を作り直して反映する。
  モジュールやクラスの読み込み時に tr() を呼んで値を固めないこと（切替が効かない）。
- 文は連結で組み立てず、%s などで差し込む（語順が言語で違うため）。
"""
from core.diag import swallow as _swallow  # r112

LANG_MODES = ("system", "ja", "en")
_LEGACY = {"auto": "system", "maya": "system", "os": "system", "": "system",
           "jp": "ja", "ja_jp": "ja", "en_us": "en"}

_lang = None          # "ja" / "en"（解決済み）
_mode = "system"
_qt_tr = None         # Qt 標準ボタン（はい / いいえ 等）の訳


def normalize(mode) -> str:
    """保存されている値を system / ja / en のどれかにする。知らない値は system。"""
    m = str(mode or "").strip().lower().replace("-", "_")
    m = _LEGACY.get(m, m)
    return m if m in LANG_MODES else "system"


def saved_mode(settings_manager) -> str:
    """設定に保存されている言語モード（以前の値は読み替える）。"""
    try:
        return normalize(settings_manager.get("ui_language", "system"))
    except Exception as _e:
        _swallow(_e, "core/i18n.py saved_mode")
        return "system"


def lang_items():
    """選択肢の (表示, 保存値)。どの言語の人にも読めるよう、表示は言語で変えない。"""
    return [("System", "system"), ("日本語", "ja"), ("English", "en")]


def _maya_language() -> str:
    """Maya の中なら Maya の表示言語。外（mayapy を含む）では空文字。"""
    try:
        import maya.cmds as cmds
        if hasattr(cmds, "about"):
            return str(cmds.about(uiLanguage=True) or "")
    except ImportError:
        pass                  # Maya 外では当然 import できない（想定内）
    except Exception as _e:
        _swallow(_e, "core/i18n.py _maya_language")
    return ""


def system_language() -> str:
    """Maya の中では Maya、外では OS の言語。日本語以外は en。"""
    name = _maya_language()
    if not name:
        try:
            from core.compat import QLocale
            name = QLocale.system().name()
        except Exception as _e:
            _swallow(_e, "core/i18n.py system_language")
    return "ja" if str(name).lower().startswith("ja") else "en"


def _qt_translation_file() -> str:
    """Qt 標準の文言の日本語訳（qtbase_ja.qm）。見つからなければ空文字。"""
    import os
    dirs = []
    try:
        from core import compat as _c
        info = _c.QtCore.QLibraryInfo
        try:
            dirs.append(info.path(info.LibraryPath.TranslationsPath))
        except AttributeError:                       # Qt5
            dirs.append(info.location(info.TranslationsPath))
        dirs.append(os.path.join(os.path.dirname(_c.QtCore.__file__), "translations"))
    except Exception as _e:
        _swallow(_e, "core/i18n.py _qt_translation_file")
    for d in dirs:
        p = os.path.join(d, "qtbase_ja.qm")
        if os.path.isfile(p):
            return p
    return ""


def _sync_qt_strings():
    """Qt 標準のボタン（Yes / Cancel 等）の文言を今の言語に合わせる。

    Maya の中では何もしない（Maya 全体の QApplication なので、Maya の文言まで変わる）。"""
    global _qt_tr
    try:
        from core import compat as _c
        app = _c.QtCore.QCoreApplication.instance()
        if app is None or _maya_language():
            return
        if _qt_tr is not None:
            app.removeTranslator(_qt_tr)
            _qt_tr = None
        if _lang == "ja":
            path = _qt_translation_file()
            t = _c.QtCore.QTranslator(app)
            if path and t.load(path):
                app.installTranslator(t)
                _qt_tr = t
    except Exception as _e:
        _swallow(_e, "core/i18n.py _sync_qt_strings")


def init(settings_manager=None):
    """起動時に一度呼ぶ。settings の "ui_language" で言語を確定する。"""
    set_language(saved_mode(settings_manager) if settings_manager is not None else "system")


def set_language(mode) -> str:
    """言語を «今» 切り替える（r135）。

    tr() は呼ばれた時点の言語を返すので、これだけでは
    生成済みのウィジェットの文字は変わらない。入れ替えは呼び出し側が
    UI を作り直すことで行う（MainWindow._relaunch_ui）。"""
    global _lang, _mode
    _mode = normalize(mode)
    _lang = _mode if _mode in ("ja", "en") else system_language()
    _sync_qt_strings()
    return _lang


def current_lang() -> str:
    global _lang
    if _lang is None:
        _lang = system_language()
    return _lang


def tr(ja: str, en: str) -> str:
    """現在の言語に応じて ja / en のどちらかを返す。"""
    return ja if current_lang() == "ja" else en
