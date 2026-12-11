# -*- coding: utf-8 -*-
"""r146: 自動命名の «ルールごとの折りたたみ» と «変数のプルダウン＋挿入»。

ユーザー指示（持ち越し分）:
  1. 自動命名のルール毎にフレームで折りたたみ
  2. 全プリセットの変数プルダウン＋テキストフィールドへの挿入ボタン

ここで固定すること:
  1) 規則は畳める。畳んだら中身が隠れ、見出し（ルート / 対象階層）は残る
  2) 読み込んだ既存の規則は畳んだ状態で並ぶ（新規追加の分は開いたまま）
  3) 変数のプルダウンは «対象階層に書いた {...} ＋ ver» を出す
  4) «挿入» はファイル名欄の **カーソル位置** に入れる（末尾固定ではない）
  5) これはプリセット毎のエディタ（＝全プリセット）で効く
"""
from _common import *  # noqa: F401,F403
from _common import app, sm, finish

from ui.settings_dialog import AutoNamingRuleRow
from core.compat import Qt

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


RULE = {"levels": "{Group}/{Set}/n{Item}",
        "filename": "{Group}_{Set}_{Item}_{ver}"}

row = AutoNamingRuleRow(directory="D:/Work/Proj", rule=dict(RULE))
row.resize(600, 300)
row.show()
app.processEvents()

# ── 1) 折りたたみ ───────────────────────────────────────────────
check(not row.is_collapsed(), "既定は開いている")
check(row._body.isVisible(), "開いていれば中身が見える")
row.set_collapsed(True)
app.processEvents()
check(row.is_collapsed(), "畳める")
check(not row._body.isVisible(), "畳んだら中身が隠れる")
check(row._head.isVisible(), "見出しは残る")
check("D:/Work/Proj" in row._title.text() and "{Group}" in row._title.text(),
      "見出しに ルート / 対象階層 が出る（%r）" % row._title.text())
row.set_collapsed(False)
app.processEvents()
check(not row.is_collapsed() and row._body.isVisible(), "開き直せる")

# 見出しが長くても、畳む・複製・削除のボタンが窓の中に見える（2026-12-11 の指摘）
row._dir_edit.setText("D:/Work/Proj/" + "VeryLongFolderName/" * 12)
app.processEvents()
row.resize(600, row.height()); app.processEvents()
for b_ in (row._fold_btn, row._dup_btn):
    g = b_.geometry()
    check(b_.isVisible() and 0 <= g.left() and g.right() <= row._head.width(),
          "長い見出しでもボタンが見える（%r / 幅 %d）" % (g, row._head.width()))
check(not row._fold_btn.icon().isNull() and not row._dup_btn.icon().isNull(), "ボタンはアイコン（文字の記号ではない）")
check(row._title.minimumSizeHint().width() == 0, "見出しの文字は縮む（«…» で省略）")
row._dir_edit.setText("D:/Work/Proj")
app.processEvents()

# 見出しは書き換えに追従する
row._dir_edit.setText("E:/Another")
app.processEvents()
check("E:/Another" in row._title.text(), "ルートを変えたら見出しも変わる")
row._dir_edit.setText("D:/Work/Proj")

# ── 2) 変数のタグ（プルダウンから変更 2026-12-09）──────────────────
items = row.var_tags()
check(items[:3] == ["{Group}", "{Set}", "{Item}"],
      "対象階層の変数が順番どおり並ぶ（%r）" % (items,))
check("{ver}" in items, "{ver} も選べる（%r）" % (items,))
row._levels_edit.setText("{Chara}/{Cut}")
app.processEvents()
items = row.var_tags()
check(items == ["{Chara}", "{Cut}", "{ver}"],
      "対象階層を書き替えたら追従する（%r）" % (items,))
from core.compat import QToolButton as _QTB
_vis = [b.text() for b in row._var_box.findChildren(_QTB) if b.isVisible()]
check(_vis == items, "書き替えた直後に古いタグが残って重ならない（見えているタグ %r）" % (_vis,))

# 同じ変数を 2 段で使っても重複して並ばない
row._levels_edit.setText("{Sec}/{Sec}/{Cut}")
app.processEvents()
items = row.var_tags()
check(items == ["{Sec}", "{Cut}", "{ver}"], "重複は 1 つにまとめる（%r）" % (items,))

# ── 3) 挿入はカーソル位置へ ─────────────────────────────────────
row._levels_edit.setText("{Group}/{Item}")
app.processEvents()
row._file_edit.setText("AB_CD")
row._file_edit.setFocus()
app.processEvents()
row._file_edit.setCursorPosition(3)          # "AB_" と "CD" の間
tag = [t for t in row._var_tags if t.text() == "{Item}"][0]
check(tag.focusPolicy() == Qt.NoFocus, "タグは押してもカーソルを奪わない")
tag.click()
app.processEvents()
check(row._file_edit.text() == "AB_{Item}CD",
      "カーソル位置に入る（%r）" % row._file_edit.text())
check(row._file_edit.cursorPosition() == 3 + len("{Item}"),
      "入れた直後の位置が変数の後ろ（%d）" % row._file_edit.cursorPosition())

# 選択していたら置き換える
row._file_edit.setText("XX_YY")
row._file_edit.setSelection(0, 2)
tag.click()
app.processEvents()
check(row._file_edit.text() == "{Item}_YY",
      "選択していたら置き換える（%r）" % row._file_edit.text())

# 入力中の欄が対象階層なら、そちらへ入る
row._levels_edit.setFocus()
app.processEvents()
row._levels_edit.setText("{Group}/{Item}/")
app.processEvents()
row._levels_edit.setCursorPosition(len("{Group}/{Item}/"))
[t for t in row._var_tags if t.text() == "{Group}"][0].click()
app.processEvents()
check(row._levels_edit.text() == "{Group}/{Item}/{Group}", "入力中の欄（対象階層）に入る（%r）" % row._levels_edit.text())

# タグは折り返して並ぶ（狭い時も全部見える）
row._levels_edit.setText("{Section}/{Category}/{Character}/{Variation}/{Department}")
app.processEvents()
row._var_box.resize(160, row._var_box.heightForWidth(160) if row._var_box.hasHeightForWidth() else 80)
row._var_flow.setGeometry(row._var_box.rect())
ys = sorted({t.geometry().y() for t in row._var_tags})
check(len(row._var_tags) == 6 and len(ys) >= 2, "幅が足りなければ折り返す（行 %d）" % len(ys))
row._levels_edit.setText("{Group}/{Item}")
app.processEvents()

# ラベルは右揃えで欄とセット（2026-12-09 の指摘）
from core.compat import QLabel as _QL
labs = {l.text(): l for l in row._body.findChildren(_QL)}
for k in ("最新表記:", "接頭辞:", "桁数:", "変数:", "ルート:"):
    if k in labs:
        check(bool(labs[k].alignment() & Qt.AlignRight), "«%s» は右揃え" % k)
row.resize(900, 400)
row.show()
app.processEvents()
gap = row._prefix_edit.geometry().left() - labs["接頭辞:"].geometry().right() if "接頭辞:" in labs else 999
check(0 <= gap <= 12, "«接頭辞:» のすぐ右に欄がある（間 %dpx）" % gap)

# ── 4) 書いた内容は今までどおり取り出せる ───────────────────────
row._file_edit.setText("{Group}_{Item}_{ver}")
d, data = row.get_data()
check(d == "D:/Work/Proj", "ルートが取れる（%r）" % (d,))
check(data["levels"] == "{Group}/{Item}", "対象階層が取れる（%r）" % (data["levels"],))
check(data["filename"] == "{Group}_{Item}_{ver}",
      "ファイル名が取れる（%r）" % (data["filename"],))

# ── 5) プリセット毎のエディタでも同じ行が使われる ───────────────
from ui.quick_nav_editor import QuickNavPresetEditor
ed = QuickNavPresetEditor(sm)
ed.resize(900, 600)
r2 = ed._add_naming_rule("D:/X", dict(RULE))
app.processEvents()
check(isinstance(r2, AutoNamingRuleRow), "プリセット毎のエディタでも同じ行")
check(r2.is_collapsed(), "読み込んだ既存の規則は畳んで並ぶ")
r3 = ed._add_naming_rule()
app.processEvents()
check(not r3.is_collapsed(), "«＋ ルールを追加» で作った分は開いたまま")
check(r2.var_tags() and r2.var_tags()[-1] == "{ver}",
      "どのプリセットでも変数のタグが使える（%r）" % (r2.var_tags(),))
ed.close()

finish(not fails)
