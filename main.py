"""
Maya File Manager — Entry Point
================================

Standalone mode
---------------
    python main.py                  → マネージャーを直接開く

Inside Maya (shelf button or userSetup.py)
------------------------------------------
    import sys
    sys.path.insert(0, r"/path/to/MayaFileManager")
    import main
    main.show_in_maya()
"""
from core.diag import swallow as _swallow  # r112

import os
import sys

# Ensure the project root is on sys.path regardless of how this is invoked
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# r146: フリーズ見張りが «止まったメインスレッドの C++ 側の呼び出し履歴» を
# 別プロセスに取らせる時の入口（core/native_stack.py）。何も表示せずに終わる。
if __name__ == "__main__" and "--mfm-native-stack" in sys.argv:
    from core.native_stack import helper_main as _ns_main
    raise SystemExit(_ns_main(sys.argv))


def _bootstrap_pyside():
    """
    When running standalone outside Maya we need to ensure a Qt application
    exists before instantiating any widgets.
    Returns (app, created_new) where created_new=True when we created the app.
    """
    from core.compat import QApplication
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
        app.setApplicationName("MayaFileManager")
        app.setOrganizationName("PointLights")
        # 【重要】スタンドアロンでは OS ネイティブのファイル/フォルダダイアログを
        # 使わない（r64）。Windows のネイティブダイアログはシェル拡張
        # （TortoiseSVN/Git の オーバーレイ、Perforce P4EXP 等）をプロセス内へ
        # 読み込み、mayapy/EXE では QFileDialog.getExistingDirectory の中で
        # プロセスごとクラッシュした（mfm_freeze.log: _browse の中で 4 秒停止
        # → プロセス消滅、2026-09-11）。Qt 製ダイアログ（テーマ適用）で統一する。
        # Maya 内モードでは Maya の QApplication を触らないためここには来ない。
        try:
            from core.compat import Qt as _Qt
            app.setAttribute(_Qt.AA_DontUseNativeDialogs, True)
        except Exception as _e:
            _swallow(_e, "main.py:48 _bootstrap_pyside")
        _apply_theme_from_settings(app)
        _apply_app_icon(app)
        return app, True
    return app, False


def _apply_app_icon(app):
    """アプリのアイコン（r146・X-3）。ウィンドウ左上・タスクバー・Alt+Tab・
    コンパクトのパック（本体の windowIcon を引き継ぐ）が同じ絵になる。

    Windows は «プロセスの実行ファイルのアイコン» をタスクバーに出すので、
    mayapy / python から起動した時（run_dev.bat）は Python のアイコンになる。
    独自の AppUserModelID を名乗るとウィンドウのアイコンが使われる。
    Maya の中では呼ばない（Maya のアイコンを奪わない）。"""
    try:
        from core.compat import QIcon
        bases = [_ROOT]
        meipass = getattr(sys, "_MEIPASS", None)      # EXE（PyInstaller）の展開先
        if meipass:
            bases.insert(0, meipass)
        cands = [os.path.join(b, "resources", "icons", n)
                 for b in bases for n in ("app.ico", "app_icon.png")]
        for path in cands:
            if os.path.isfile(path):
                icon = QIcon(path)
                if not icon.isNull():
                    app.setWindowIcon(icon)
                    break
    except Exception as _e:
        _swallow(_e, "main.py _apply_app_icon(icon)")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "PointLights.MayaFileManager")
        except Exception as _e:
            _swallow(_e, "main.py _apply_app_icon(appid)")


def _setup_error_logging():
    """
    未捕捉例外を ~/.maya_file_manager/error.log に記録し、
    可能ならダイアログでも表示する（console=False のEXEでは必須）。
    """
    import traceback
    from pathlib import Path
    from datetime import datetime

    log_dir = Path.home() / ".maya_file_manager"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "error.log"

    # ネイティブクラッシュ(C++層segfault等)もcrash.logに記録する
    # ファイルハンドルはGC防止のためグローバル保持
    global _crash_log_handle
    try:
        import faulthandler
        _crash_log_handle = open(log_dir / "crash.log", "a", encoding="utf-8")
        from datetime import datetime as _dt
        _crash_log_handle.write(f"\n===== session start {_dt.now():%Y-%m-%d %H:%M:%S} =====\n")
        _crash_log_handle.flush()
        faulthandler.enable(_crash_log_handle)
    except Exception as _e:
        _swallow(_e, "main.py:78 _setup_error_logging")

    def _hook(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"\n===== {stamp} =====\n{text}")
        except OSError:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        try:
            from core.compat import QApplication, QMessageBox
            if QApplication.instance():
                QMessageBox.critical(
                    None, "Maya File Manager — エラー",
                    f"予期しないエラーが発生しました。\n\n{exc_value}\n\n"
                    f"詳細ログ: {log_file}")
        except Exception as _e:
            _swallow(_e, "main.py:97 _hook")

    sys.excepthook = _hook
    return log_file


def _report_window_error(exc):
    """MainWindow 生成失敗をユーザーに見える形で報告する。"""
    import traceback
    from pathlib import Path
    from datetime import datetime
    log_file = Path.home() / ".maya_file_manager" / "error.log"
    text = traceback.format_exc()
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} (MainWindow) =====\n{text}")
    except OSError:
        pass
    from core.compat import QMessageBox
    QMessageBox.critical(
        None, "Maya File Manager — 起動エラー",
        f"マネージャーウィンドウの作成に失敗しました。\n\n{exc}\n\n"
        f"詳細ログ: {log_file}")


def _apply_theme_from_settings(app):
    """
    Apply the design-token driven theme (config/design_tokens.json)。
    モードは設定 "theme"（dark / light）に従う（r82。以前は dark 固定で、
    設定ダイアログのテーマ選択が効いていなかった）。
    Falls back to the legacy basic palette if the theme engine fails.
    """
    mode = "dark"
    try:
        from core.settings_manager import SettingsManager
        mode = SettingsManager().get("theme", "dark")
        if mode not in ("dark", "light", "system"):   # r134: system を許容
            mode = "dark"
    except Exception as _e:
        _swallow(_e, "main.py:137 _apply_theme_from_settings")
    try:
        from core.theme_engine import apply_theme
        apply_theme(app, mode=mode)
        return
    except Exception as e:
        print(f"[MayaFileManager] theme_engine failed, using fallback palette: {e}")
        _apply_fallback_palette(app)


def _apply_fallback_palette(app):
    """Legacy basic dark palette (kept as a safety net)."""
    from core.compat import QPalette, QColor
    palette = QPalette()
    palette.setColor(QPalette.Window,          QColor(45, 45, 45))
    palette.setColor(QPalette.WindowText,      QColor(210, 210, 210))
    palette.setColor(QPalette.Base,            QColor(30, 30, 30))
    palette.setColor(QPalette.AlternateBase,   QColor(50, 50, 50))
    palette.setColor(QPalette.ToolTipBase,     QColor(60, 60, 60))
    palette.setColor(QPalette.ToolTipText,     QColor(210, 210, 210))
    palette.setColor(QPalette.Text,            QColor(210, 210, 210))
    palette.setColor(QPalette.Button,          QColor(55, 55, 55))
    palette.setColor(QPalette.ButtonText,      QColor(210, 210, 210))
    palette.setColor(QPalette.BrightText,      QColor(255, 80, 80))
    palette.setColor(QPalette.Link,            QColor(80, 160, 230))
    palette.setColor(QPalette.Highlight,       QColor(42, 80, 128))
    palette.setColor(QPalette.HighlightedText, QColor(240, 240, 240))
    app.setPalette(palette)
    app.setStyle("Fusion")


# ---------------------------------------------------------------------------
# Standalone entry
# ---------------------------------------------------------------------------

def _log_env(tag: str):
    """実行環境（Python/Qt/PySide/Maya）を起動タイムラインへ記録する。
    Maya 2027 等、バージョン差の切り分けに使う。"""
    try:
        import platform
        from ui.browser_panel import _mfm_timeline
        from core.compat import QtCore
        pyside = ""
        try:
            import PySide6
            pyside = "PySide6 " + PySide6.__version__
        except Exception:
            try:
                import PySide2
                pyside = "PySide2 " + PySide2.__version__
            except Exception as _e:
                _swallow(_e, "main.py:188 _log_env")
        maya = ""
        try:
            import maya.cmds as cmds
            maya = " / Maya " + str(cmds.about(version=True))
        except Exception as _e:
            _swallow(_e, "main.py:194 _log_env")
        _mfm_timeline("env[%s]: python %s / qt %s / %s%s / %s / exe=%s"
                      % (tag, sys.version.split()[0], QtCore.qVersion(),
                         pyside, maya, platform.platform(), sys.executable))
    except Exception as _e:
        _swallow(_e, "main.py:199 _log_env")


def run_standalone(skip_launcher: bool = True):
    """スタンドアロン起動。**常にマネージャーを直接開く**（r111）。

    旧 Launcher ダイアログ（Maya バージョンを選んでから開く）は廃止した。
    Maya の起動はマネージャー側のヘッダから行えるため、起動のたびに
    1 枚挟む意味が無くなったため（2026-10 指示）。
    引数 skip_launcher は後方互換のために残しているが参照しない。
    """
    app, created = _bootstrap_pyside()
    _setup_error_logging()
    _log_env("standalone")

    # r126: **マネージャーは 1 つだけ。** 2 つ目は既に開いている方を前面に
    # 出して静かに終わる。理由は core/single_instance.py の冒頭に書いた
    # （設定の取り合い・Maya 起動時のポートの取り合い）。
    # 環境変数 MFM_ALLOW_MULTI=1 で解除できる（調査用）。
    _single = None
    if not os.environ.get("MFM_ALLOW_MULTI"):
        try:
            from core.single_instance import SingleInstance
            _single = SingleInstance()
            if not _single.acquire():
                _single.notify_existing()
                print("[main] 既にマネージャーが開いています。そちらを前面に出しました。")
                return
        except Exception as _e:
            _swallow(_e, "main.py run_standalone(single instance)")
            _single = None

    from core.settings_manager import SettingsManager
    sm = SettingsManager()

    # UI表示言語を確定（auto=Mayaの言語モード追従 / ja / en。再起動で反映）
    from core import i18n
    i18n.init(sm)

    try:
        _win = _open_main_window(sm, maya_installation=None)
    except Exception as e:
        _report_window_error(e)
        sys.exit(1)

    register_main_window(_win)

    if _single is not None:
        # 2 つ目が起動したら、この窓を前に出す（最小化されていても戻す）
        # r135: 捕捉した窓ではなく «今生きている窓» を見る。
        def _raise_existing(_w=None):
            w = active_main_window() or _win
            try:
                # r146 後半: コンパクト中なら «コンパクトの開き方» で開く。
                # ここで素の show() を呼ぶと、コンパクト側は «まだ畳んで
                # いるつもり» のままなので、本体とパックが両方出たまま
                # 止まる（ユーザー報告 2026-10-14）。状態の持ち主は
                # CompactController 1 つに保つ。
                c = getattr(w, "_compact_ctl", None)
                if c is not None and c.is_active():
                    c.expand()
                    return
                from core.compat import Qt as _Qt
                w.setWindowState((w.windowState() & ~_Qt.WindowMinimized)
                                 | _Qt.WindowActive)
                w.show()
                w.raise_()
                w.activateWindow()
            except Exception as _e:
                _swallow(_e, "main.py _raise_existing")
        _single.set_second_launch_handler(_raise_existing)

    if created:
        from core.compat import exec_app
        sys.exit(exec_app(app))


def _open_main_window(settings_manager, maya_installation=None):
    from ui.main_window import MainWindow
    win = MainWindow(settings_manager, maya_installation=maya_installation)
    win.show()
    win.raise_()
    return win


# ---------------------------------------------------------------------------
# Inside-Maya entry
# ---------------------------------------------------------------------------

_maya_window_instance = None
_crash_log_handle = None
# r135: テーマ/言語の変更で MainWindow を作り直すので、«今生きている窓» を
# ここで持つ。単一起動ガードの «2 つ目が来たら前面に出す» が古い窓を
# 指したままになるのを防ぐ。
_active_main_window = None


def register_main_window(win, in_maya=False):
    """作り直した MainWindow を登録する（r135）。"""
    global _active_main_window, _maya_window_instance
    _active_main_window = win
    if in_maya:
        _maya_window_instance = win
    return win


def active_main_window():
    return _active_main_window


def show_in_maya():
    """
    Show (or raise) the manager window when called from inside Maya.
    Safe to call multiple times – will raise the existing window if open.
    """
    global _maya_window_instance

    app, _ = _bootstrap_pyside()
    _log_env("in-maya")

    from core.maya_version import get_current_maya_version
    from core.settings_manager import SettingsManager

    maya_ver = get_current_maya_version()
    sm = SettingsManager(maya_version=maya_ver)

    # UI表示言語を確定（auto=Mayaの言語モード追従 / ja / en）
    from core import i18n
    i18n.init(sm)

    # Maya 内では Maya 側の QApplication に stylesheet/palette を «当てない»
    # （Maya 全体の見た目を壊すため）。ただしウィジェット個別のスタイルが
    # 参照するテーマモードだけは設定に合わせておく（r82）。
    try:
        from core.theme_engine import set_mode
        set_mode(sm.get("theme", "dark"))
    except Exception as _e:
        _swallow(_e, "main.py:275 show_in_maya")

    if _maya_window_instance is not None:
        try:
            _maya_window_instance.raise_()
            _maya_window_instance.activateWindow()
            return _maya_window_instance
        except RuntimeError:
            # C++ object deleted
            _maya_window_instance = None

    from ui.main_window import MainWindow
    win = MainWindow(sm, maya_installation=None)

    # Attempt to parent to Maya's main window for proper docking behaviour
    try:
        from maya.OpenMayaUI import MQtUtil
        from core.compat import QWidget
        try:
            from PySide6.QtCore import Qt
            from shiboken6 import wrapInstance
        except ImportError:
            from PySide2.QtCore import Qt
            from shiboken2 import wrapInstance
        maya_main_ptr = MQtUtil.mainWindow()
        if maya_main_ptr:
            maya_main = wrapInstance(int(maya_main_ptr), QWidget)
            win.setParent(maya_main, win.windowFlags())
    except Exception as _e:
        _swallow(_e, "main.py:304 show_in_maya")

    win.show()
    win.raise_()
    _maya_window_instance = win
    return win


# ---------------------------------------------------------------------------
# Maya plugin stubs (optional: register as a Maya plugin)
# ---------------------------------------------------------------------------

def initializePlugin(plugin):  # noqa: N802
    """Maya plugin initialize – registers a menu item."""
    try:
        import maya.api.OpenMaya as om
        om.MFnPlugin(plugin, "PointLights", "1.0")
        try:
            import maya.cmds as cmds
            cmds.setParent("MayaWindow|mainMenuBar", menu=True)
            if not cmds.menu("MFMMenu", exists=True):
                cmds.menu("MFMMenu", label="File Manager", tearOff=True)
            cmds.setParent("MFMMenu", menu=True)
            cmds.menuItem(label="Open File Manager",
                          command="import main; main.show_in_maya()")
        except Exception as _e:
            _swallow(_e, "main.py:330 initializePlugin")
    except Exception as _e:
        _swallow(_e, "main.py:332 initializePlugin")


def uninitializePlugin(plugin):  # noqa: N802
    try:
        import maya.cmds as cmds
        if cmds.menu("MFMMenu", exists=True):
            cmds.deleteUI("MFMMenu")
    except Exception as _e:
        _swallow(_e, "main.py:341 uninitializePlugin")


# ---------------------------------------------------------------------------
# セルフチェック（r121）
# ---------------------------------------------------------------------------

# 2026-10-05 実機障害: spec の excludes に 'xml' が入っていたため、EXE 版
# でだけ core.integrations の import が失敗し、Git / SVN / Perforce /
# クラウドの連携が丸ごと無効になっていた。開発版では標準ライブラリが普通に
# 入っているので誰も気付けず、そのまま配布してしまった。
#
# 以後、**ビルドした EXE そのもの** に対して CI がこれを実行する。
# 「開発版では動くのにリリース版だけ機能が欠ける」を機械で止めるための関所。
# 新しい機能を足したら、その要になるモジュールをここへ追加すること。
_REQUIRED_MODULES = [
    # インストーラから引き継いだ制限の回避（r155。欠けると Maya で Arnold が読めない）
    "core.redirection_guard",
    # 外部サービス連携（ここが落ちるとバッジも右クリックメニューも消える）
    "core.integrations",
    "core.integrations.manager",
    "core.integrations.git_provider",
    "core.integrations.svn_provider",
    "core.integrations.p4_provider",
    "core.integrations.cloud_provider",
    "xml.etree.ElementTree",
    # 更新の確認と書庫（r163。2026-12-15 実機障害: urllib.request が email を読めず
    # Update ボタンが出なかった）
    "urllib.request",
    "http.client",
    "email.utils",
    "ssl",
    "core.updater",
    "core.archive_browse",
    "core.win_shell_archive",
    # DCC 連携
    "core.maya_bridge",
    "core.blender_bridge",
    "core.dcc_save",
    "core.dcc_caps",
    # 画面
    "ui.main_window",
    "ui.browser_panel",
    "ui.browser_column_view",
    "ui.browser_delegates",
    "ui.flat_column",
    "ui.dialog_util",
    "ui.maya_bridge_dialog",
    "ui.maya_launch_dialog",
    "ui.busy_overlay",
    "ui.overwrite_guard",
    "ui.settings_dialog",
    "ui.save_dialog",
    # 下回り
    "core.settings_manager",
    "core.theme_engine",
    "core.display_names",
    "core.p4_record",
    "core.copy_progress",
    "core.thumbnail_generator",
    "core.file_operations",
    "core.undo_stack",
    "core.path_guard",
    "core.log_dir",
]


def _selfcheck_dcc_codes():
    """Maya へ送るコードを全部作り、構文を確かめる。失敗の一覧を返す。"""
    import traceback
    bad = []

    def _try(name, make, mode="exec"):
        try:
            src = make()
            if not isinstance(src, str) or not src.strip():
                raise ValueError("空のコード")
            try:
                compile(src, "<%s>" % name, mode)
            except SyntaxError:
                compile(src, "<%s>" % name, "eval" if mode == "exec" else "exec")
        except Exception as e:
            bad.append(("dcc-code " + name, repr(e), traceback.format_exc()))

    from core import maya_save_watch as sw, maya_open_guard as og, dcc_save, maya_project
    for lang in ("ja", "en"):
        _try("save_watch(%s)" % lang, lambda: sw._maya_source("C:/x/log.txt", lang))
        _try("save_watch_install(%s)" % lang, lambda: sw.install_code("C:/x/log.txt", lang), "eval")
    _try("p4_table", lambda: sw.p4_table_code({"exe": "p4", "base": [], "clients": []}), "eval")
    _try("open_stmt", lambda: og.open_stmt("C:/x/a.ma"))
    _try("arnold_code", lambda: og.arnold_code("C:/x/a.ma"))
    _try("unlock_code", lambda: og.unlock_code("C:/x/a.ma"))
    _try("unlock_src", lambda: og.UNLOCK_SRC)
    import tempfile
    import os as _os
    with tempfile.TemporaryDirectory(prefix="mfm_selfcheck_") as _d:
        _os.makedirs(_os.path.join(_d, "scenes"))
        open(_os.path.join(_d, "workspace.mel"), "w").close()
        _try("setproject", lambda: maya_project.setproject_code(_os.path.join(_d, "scenes", "a.ma")))
    for mode in ("save", "export"):
        _try("dcc_save(%s)" % mode, lambda: dcc_save.maya_code("C:/x/a.ma", mode, {}))
    return bad


def selfcheck(out_path: str = "") -> int:
    """必要なモジュールが «この実行形態で» 全部読めるかを確かめる。
    0=すべて揃っている / 1=欠けがある（CI はここで落とす）。

    【重要】この EXE は **ウィンドウアプリ（console=False）** としてビルド
    される。その形態では sys.stdout / sys.stderr が無い（None）ので、
    print() はそれ自体が落ちる。結果は **必ずファイルへ** 書き、標準出力へは
    «書ければ書く» に留める。未処理例外もメッセージボックスで CI を
    止めてしまうので、ここで全部受け止める（2026-10-05 実機）。
    """
    import importlib
    import traceback
    lines = []

    def say(text):
        lines.append(text)
        try:
            if sys.stdout is not None:
                sys.stdout.write(text + "\n")
        except Exception:
            pass

    code = 1
    try:
        missing = []
        for name in _REQUIRED_MODULES:
            try:
                importlib.import_module(name)
            except Exception as e:
                missing.append((name, repr(e), traceback.format_exc()))
        # 連携プロバイダが 4 種そろっているか（import だけでなく実体で確認）
        try:
            from core.integrations import get_manager
            keys = sorted(p.key for p in get_manager().providers)
            if keys != ["cloud", "git", "p4", "svn"]:
                missing.append(("integrations.providers",
                                "プロバイダが揃っていない: %r" % (keys,), ""))
        except Exception as e:
            missing.append(("integrations.providers", repr(e),
                            traceback.format_exc()))

        # r154（2026-11-24 実機障害）: Maya へ送るコードを «この実行形態で» 実際に作って
        # 構文まで確かめる。v0.9.29 は inspect.getsource が配布版で失敗し、保存の見張りの
        # コードが作れず Maya 側の確認が全部消えていた（import だけの検査では通っていた）。
        for name, err, tb in _selfcheck_dcc_codes():
            missing.append((name, err, tb))

        # r163（2026-12-15 実機障害）: 配布版で Update の確認が «No module named 'email'» で
        # 失敗し、ボタンが一度も出なかった。CI（MFM_SELFCHECK_NET=1）では実際に
        # GitHub から最新リリースを取れるところまで、この実行形態で確かめる。
        if os.environ.get("MFM_SELFCHECK_NET"):
            try:
                from core import updater as _up
                import urllib.request as _ur
                with _up._get(_up.API_LATEST, 20) as _r:
                    _data = _r.read()
                if not _data:
                    missing.append(("updater.fetch", "空の応答", ""))
                else:
                    say("[selfcheck] updater: GitHub の最新リリースを取得できた（%d バイト）" % len(_data))
            except Exception as e:
                missing.append(("updater.fetch", repr(e), traceback.format_exc()))

        if missing:
            say("[selfcheck] NG — 欠けている機能があります（%d 件）"
                % len(missing))
            for name, err, tb in missing:
                say("  - %s: %s" % (name, err))
                if tb:
                    say("    " + tb.replace("\n", "\n    ").rstrip())
            code = 1
        else:
            say("[selfcheck] OK — 必要なモジュール %d 件すべて読み込めました"
                % len(_REQUIRED_MODULES))
            code = 0
    except BaseException as e:            # noqa: BLE001 — CI を止めない
        say("[selfcheck] NG — セルフチェック自体が落ちました: %r" % (e,))
        try:
            say(traceback.format_exc())
        except Exception:
            pass
        code = 1

    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except Exception:
            pass
    return code


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Maya File Manager")
    parser.add_argument("--no-launcher", action="store_true",
                        help="（廃止）常にマネージャーを直接開くため、指定しても動作は変わらない")
    parser.add_argument("--maya-ver", default="",
                        help="使用する Maya バージョン (例: 2027)")
    parser.add_argument("--selfcheck", action="store_true",
                        help="画面を出さずに «機能が揃っているか» だけ検査して終了"
                             "（CI がビルドした EXE に対して実行する）")
    parser.add_argument("--selfcheck-out", default="",
                        help="セルフチェックの結果を書き出すファイル。"
                             "ウィンドウアプリでは標準出力が無いので CI はこれを読む")
    args = parser.parse_args()

    if args.selfcheck:
        raise SystemExit(selfcheck(args.selfcheck_out))

    # r155: インストーラから起動された時に引き継がれる «ジャンクションを辿らない»
    # 制限（RedirectionGuard）が掛かっていたら、エクスプローラー経由で起動し直す。
    # 掛かったままだと、ここから起動した Maya で Arnold が読み込めない。
    try:
        from core import redirection_guard as _rg
        from core.log_dir import user_log_dir as _uld

        def _rg_log(msg):
            import time
            try:
                with open(os.path.join(_uld(), "mfm_launch.log"), "a",
                          encoding="utf-8") as _f:
                    _f.write("[%s pid=%d] %s\n" % (
                        time.strftime("%m-%d %H:%M:%S"), os.getpid(), msg))
            except Exception:
                pass
        if _rg.relaunch_via_explorer_if_needed(log=_rg_log):
            raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        pass

    run_standalone(skip_launcher=args.no_launcher)
