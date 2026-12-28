# -*- coding: utf-8 -*-
"""r147: アドレス欄に «存在しないパス／ファイル» を入れて Enter した時の後始末。

ユーザー報告 2026-11-30:
  「存在しないパスを直接入力して実行すると相当無様なバグり方をします。
    存在しないファイルの直接実行でも同じ事です。」

旧版: 日本語固定のメッセージだけ出し、アドレス欄には間違ったパスが残る。
カラムは元の場所のままなので、表示と欄が食い違う。相対パスは Manager の
作業フォルダが起点で、別の場所へ飛ぶ／別のファイルを開くことがあった。
到達確認のキャッシュ（30 秒）で、直後に作ったフォルダへも行けなかった。
"""
import os
from _common import *  # noqa: F401,F403
from _common import (app, make_panel, find_item_wait as find_item,
                     tmpdir, finish, run, QTest)
import ui.browser_panel as bp

root = tmpdir()
os.makedirs(os.path.join(root, "sub"))
open(os.path.join(root, "scene.ma"), "w").close()

b = make_panel(1100, 650)
b.navigate_to(root)

opened = []
bp.open_with_default_app = lambda p: opened.append(p)
msgs = []
b.status_message.connect(msgs.append)


# 赤枠は 1.5 秒で消える。待つ間に UI が 1 秒ほど止まると、見た時にはもう消えているので、出た時に控える
flashed = []
_flash = b._addr_bar.flash_error


def _flash_and_note(path=""):
    _flash(path)
    flashed.append(bool(b._addr_bar.dir_edit.styleSheet()))


b._addr_bar.flash_error = _flash_and_note


def _settle(ms=700):
    QTest.qWait(ms)
    app.processEvents()


def _norm(p):
    return os.path.normcase(os.path.normpath(p or "")).replace("\\", "/")


def _state():
    cv = b._column_view
    return (b._current_path,
            tuple(cv._path_for_index(c.rootIndex()) for c in cv._live_columns()))


def _enter_dir(text):
    b._addr_bar.dir_edit.setText(text)
    b._addr_bar.dir_edit.returnPressed.emit()


def s1():
    assert find_item(b, "scene.ma")[0], "カラムに項目が出ていない"
    before = _state()
    hist = len(b._history)

    # ── 1) 存在しないフォルダ ────────────────────────────────────
    bad = os.path.join(root, "no_such_dir", "deeper")
    msgs.clear()
    _enter_dir(bad)
    _settle()
    assert _state() == before, ("移動している", before, _state())
    assert len(b._history) == hist, "履歴に積まれている"
    assert _norm(b._addr_bar.text()) == _norm(b._current_path), \
        ("アドレス欄に間違ったパスが残っている", b._addr_bar.text())
    assert flashed and flashed[-1], "失敗が目で分からない（赤枠なし）"
    assert any(os.path.normpath(bad) in m for m in msgs), ("メッセージに入れたパスが無い", msgs)
    print("missing folder: nothing moves, the bar returns, the field flashes: OK")

    # ── 2) 存在しないファイル（ファイル名欄で Enter）─────────────────
    msgs.clear(); opened.clear()
    b._addr_bar.setText(b._current_path)
    b._addr_bar.file_edit.setText("no_such_file.ma")
    b._addr_bar.file_edit.returnPressed.emit()
    _settle()
    assert opened == [], ("存在しないのに開こうとしている", opened)
    assert _state() == before, "移動している"
    assert b._addr_bar.file_edit.text() == "", \
        ("ファイル名欄に存在しない名前が残っている", b._addr_bar.file_edit.text())
    assert any("no_such_file.ma" in m for m in msgs), msgs
    print("missing file: nothing opens, the file field is cleared: OK")

    # ── 3) 相対パスは «今いるフォルダ» が起点 ─────────────────────
    opened.clear()
    cwd = os.getcwd()
    try:
        os.chdir(tmpdir())          # 作業フォルダには scene.ma が無い
        _enter_dir("scene.ma")
        _settle()
    finally:
        os.chdir(cwd)
    assert opened == [os.path.normpath(os.path.join(root, "scene.ma"))], \
        ("相対パスが今いるフォルダ起点になっていない", opened)
    _enter_dir("sub")
    _settle(1000)
    assert _norm(b._current_path) == _norm(os.path.join(root, "sub")), \
        ("相対フォルダへ移動していない", b._current_path)
    print("relative names resolve against the shown folder: OK")

    # ── 4) 直後に作ったフォルダへ行ける（キャッシュで弾かない）──────
    later = os.path.join(root, "sub", "made_later")
    _enter_dir(later)
    _settle()
    assert _norm(b._current_path) == _norm(os.path.join(root, "sub"))
    os.makedirs(later)
    _enter_dir(later)
    _settle(1000)
    assert _norm(b._current_path) == _norm(later), \
        ("作った直後のフォルダへ行けない（到達確認のキャッシュ）", b._current_path)
    print("a folder created right after a miss is reachable: OK")
    finish(True)


run(s1, delay=900)
