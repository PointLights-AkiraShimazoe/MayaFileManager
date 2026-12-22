# -*- coding: utf-8 -*-
"""r157: アドレス欄に Windows の «\\» 区切りのフルパスを入れて Enter（ユーザー報告 2026-12-21）。

  「パスフィールドにフルパス記入でエンターの実行ですが、win パスだと出来ないようです。
    \\ も対応出来る様にしておいてください。」

«/» で入れた時と同じ結果（同じフォルダへ移動・同じファイルを開く）になることを確かめる。
"""
import os
from _common import *  # noqa: F401,F403
from _common import (app, make_panel, find_item_wait as find_item,
                     tmpdir, finish, run, QTest)
import ui.browser_panel as bp

root = tmpdir()
deep = os.path.join(root, "sc03", "sh020 v2", "anim")
os.makedirs(deep)
other = os.path.join(root, "other")
os.makedirs(other)
open(os.path.join(deep, "shot.ma"), "w").close()
# 名前に本当に «¥» を含むフォルダ（読み替えで行けなくなってはいけない）
yen_named = os.path.join(root, "price\u00a5100")
os.makedirs(yen_named)

b = make_panel(1100, 650)
opened = []
bp.open_with_default_app = lambda p: opened.append(p)


def _settle(ms=900):
    QTest.qWait(ms)
    app.processEvents()


def _norm(p):
    return os.path.normcase(os.path.normpath(p or "")).replace("\\", "/")


def _enter_dir(text):
    b._addr_bar.dir_edit.setText(text)
    b._addr_bar.dir_edit.returnPressed.emit()


def _live_roots():
    cv = b._column_view
    return [_norm(cv._path_for_index(c.rootIndex())) for c in cv._live_columns()]


def _go_other():
    b.navigate_to(other)
    _settle()
    assert _norm(b._current_path) == _norm(other), b._current_path


def s1():
    fwd = deep.replace("\\", "/")
    bsl = deep.replace("/", "\\")
    cases = [
        ("スラッシュ", fwd),
        ("バックスラッシュ", bsl),
        ("末尾にバックスラッシュ", bsl + "\\"),
        ("混在", fwd.rsplit("/", 1)[0].replace("/", "\\") + "/" + fwd.rsplit("/", 1)[1]),
        ("引用符付き", '"%s"' % bsl),
        ("前後の空白", "  %s  " % bsl),
    ]
    results = {}
    for label, text in cases:
        _go_other()
        _enter_dir(text)
        _settle()
        ok_cur = _norm(b._current_path) == _norm(deep)
        ok_col = _norm(deep) in _live_roots()
        results[label] = (ok_cur, ok_col, b._current_path)
        print("%s: current=%s column=%s (%r)" % (label, ok_cur, ok_col, text))
    bad = {k: v for k, v in results.items() if not (v[0] and v[1])}
    assert not bad, ("移動できない", bad)
    # «/» と «\\» で表示（アドレス欄）が同じ
    _go_other(); _enter_dir(fwd); _settle(); a1 = b._addr_bar.text()
    _go_other(); _enter_dir(bsl); _settle(); a2 = b._addr_bar.text()
    assert a1 == a2, ("欄の表示が入れ方で変わる", a1, a2)

    # 別のドライブ（テストの置き場所。一時フォルダと違うドライブのことが多い）
    here = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs"))
    for label, text in (("別ドライブ /", here.replace("\\", "/")),
                        ("別ドライブ \\", here.replace("/", "\\")),
                        ("別ドライブ 小文字", here.replace("/", "\\").lower())):
        _go_other()
        _enter_dir(text)
        _settle(1500)
        ok = _norm(b._current_path) == _norm(here) and _norm(here) in _live_roots()
        print("%s: %s (%r -> %r)" % (label, ok, text, b._current_path))
        assert ok, ("別ドライブへ移動できない", label, text, b._current_path, _live_roots())

    # ファイルのフルパス（\\）を入れて Enter → そのファイルが対象になる（/ と同じ）
    f_bsl = os.path.join(deep, "shot.ma").replace("/", "\\")
    f_fwd = f_bsl.replace("\\", "/")
    res = []
    for t in (f_fwd, f_bsl):
        _go_other(); opened.clear()
        _enter_dir(t); _settle()
        res.append((_norm(b._current_path), [_norm(p) for p in opened]))
    assert res[0] == res[1], ("ファイルのパスで / と \\ の結果が違う", res)
    assert res[1][1] or res[1][0] == _norm(deep), ("ファイルのパスで何も起きない", res)
    print("file path: same result for / and \\ :", res[1])

    # 日本語の文書から写したパス（区切りが ¥ / ￥ / ＼）。«\\» と同じ所へ行く
    for label, ch in (("円記号 ¥", "\u00a5"), ("全角 ￥", "\uffe5"), ("全角 ＼", "\uff3c")):
        _go_other()
        _enter_dir(bsl.replace("\\", ch))
        _settle(1200)
        ok = _norm(b._current_path) == _norm(deep) and _norm(deep) in _live_roots()
        print("%s: %s (%r)" % (label, ok, b._current_path))
        assert ok, ("円記号の区切りで移動できない", label, b._current_path)
    # 名前に ¥ を含む実在フォルダは、そのまま行ける（読み替えない）
    _go_other()
    _enter_dir(yen_named.replace("/", "\\"))
    _settle(1200)
    assert _norm(b._current_path) == _norm(yen_named), ("¥ 入りの実名フォルダ", b._current_path)
    # 存在しないパス（¥ 入り）は従来どおり元の場所に留まる
    _go_other()
    _enter_dir(os.path.join(root, "nope\u00a5x"))
    _settle(1200)
    assert _norm(b._current_path) == _norm(other), ("存在しないパスで動いた", b._current_path)
    print("yen separators: OK")
    finish(True)


if os.name != "nt":
    # POSIX では «\\» はファイル名に使える普通の文字（区切りではない）ので対象外
    print("skip: Windows 専用")
    finish(True)
else:
    run(s1, delay=900, timeout=120000)
