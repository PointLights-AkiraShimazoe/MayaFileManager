# -*- coding: utf-8 -*-
"""設定の書き出し／読み込みダイアログ（r147、仕様は core/settings_share.py）。

UI の方針: 欄の見出しは単語だけ。説明はマウスオーバー（ツールチップ）に置く。
"""
import os

from core.diag import swallow as _swallow
from core.i18n import tr
from core.ui_scale import dpx
from core import settings_share as ss
from ui.dialog_util import apply_window_buttons
from core.compat import (
    Qt, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QCheckBox, QFrame,
    QMessageBox, QWidget, QScrollArea,
)


def _section(text):
    lab = QLabel(text)
    f = lab.font()
    f.setBold(True)
    lab.setFont(f)
    return lab


# ── 書き出し ─────────────────────────────────────────────────────
class ExportDialog(QDialog):
    def __init__(self, sm, parent=None):
        super().__init__(parent)
        self._sm = sm
        self.setWindowTitle(tr("設定の書き出し", "Export Settings"))
        self.setObjectName("mfmExportSettings")
        apply_window_buttons(self)       # ✕ を押せるように（r146）
        lay = QVBoxLayout(self)
        lay.setContentsMargins(dpx(10), dpx(10), dpx(10), dpx(10))
        lay.setSpacing(dpx(6))

        prof = ss.ProfileStore(sm).active()
        self.main_cb = QCheckBox(tr("メイン (%s)", "Main (%s)") % prof)
        self.main_cb.setToolTip(tr(
            "今の設定（表示・クリック動作・共通の自動命名・リファレンスプリセット）。\n"
            "窓の位置・Maya の場所・ポート番号など、その PC だけの値は入りません。",
            "Current preferences (display, click actions, shared auto naming,\n"
            "reference presets). Machine-only values such as window position,\n"
            "Maya location and ports are not included."))
        lay.addWidget(self.main_cb)

        lay.addWidget(_section(tr("プリセット", "Presets")))
        # QListWidget のチェックはダークテーマで枠が見えない。テーマで描き分けて
        # ある普通のチェックボックスを並べる。
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(dpx(4), dpx(2), dpx(4), dpx(2))
        bl.setSpacing(dpx(2))
        self.preset_cbs = []
        for name in ss.preset_names(sm):
            cb = QCheckBox(name)
            cb.toggled.connect(lambda *_a: self._sync())
            bl.addWidget(cb)
            self.preset_cbs.append(cb)
        bl.addStretch(1)
        self.preset_area = QScrollArea()
        self.preset_area.setWidgetResizable(True)
        self.preset_area.setWidget(box)
        self.preset_area.setMinimumHeight(dpx(140))
        self.preset_area.setToolTip(tr(
            "Preset バーのプリセット（ボタンと、そのプリセットの自動命名）。複数選べます。",
            "Preset bar presets (buttons and their auto naming). Pick any number."))
        lay.addWidget(self.preset_area)

        row = QHBoxLayout()
        self.all_btn = QPushButton(tr("全選択", "All"))
        self.all_btn.clicked.connect(self._toggle_all)
        row.addWidget(self.all_btn)
        row.addStretch(1)
        self.ok_btn = QPushButton(tr("書き出し", "Export"))
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._on_ok)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.clicked.connect(self.reject)
        row.addWidget(self.ok_btn)
        row.addWidget(cancel)
        lay.addLayout(row)

        self.main_cb.toggled.connect(self._sync)
        self._sync()
        self.written = None

    def selected_presets(self):
        return [cb.text() for cb in self.preset_cbs if cb.isChecked()]

    def _toggle_all(self):
        on = len(self.selected_presets()) < len(self.preset_cbs)
        for cb in self.preset_cbs:
            cb.setChecked(on)

    def _sync(self):
        self.ok_btn.setEnabled(self.main_cb.isChecked() or bool(self.selected_presets()))

    def export_to(self, path):
        data = ss.build_share(self._sm, self.main_cb.isChecked(),
                              self.selected_presets())
        self.written = ss.write_share(path, data)
        return self.written

    def _on_ok(self):
        start = os.path.join(os.path.expanduser("~"), "mfm_settings" + ss.EXT)
        from ui.dialog_util import pick_save_file
        path, _f = pick_save_file(
            self, tr("書き出し先", "Export to"), start,
            tr("設定ファイル (*%s)", "Settings file (*%s)") % ss.EXT)
        if not path:
            return
        try:
            self.export_to(path)
        except Exception as e:
            QMessageBox.warning(self, tr("書き出し", "Export"),
                                tr("書き出せませんでした: %s", "Could not export: %s") % e)
            return
        self.accept()


# ── 読み込み ─────────────────────────────────────────────────────
SKIP = "__skip__"
SAME = "__same__"


class ImportDialog(QDialog):
    """左に読み込むプリセット名、右に行き先（入力もできるプルダウン）。

    プルダウン: «同名で上書き»（同名が無ければ «同名で追加»）／«読み込まない»／
    既存のプリセット名。新しい名前は直接入力する。"""

    def __init__(self, sm, data, parent=None, source_name=""):
        super().__init__(parent)
        self._sm = sm
        self._data = data
        self._profiles = ss.ProfileStore(sm)
        self.setWindowTitle(tr("設定の読み込み", "Import Settings"))
        self.setObjectName("mfmImportSettings")
        apply_window_buttons(self)       # ✕ を押せるように（r146）
        lay = QVBoxLayout(self)
        lay.setContentsMargins(dpx(10), dpx(10), dpx(10), dpx(10))
        lay.setSpacing(dpx(6))

        # メイン
        self.main_mode = None
        if "main" in data:
            lay.addWidget(_section(tr("メイン", "Main")))
            g = QGridLayout()
            self.main_mode = QComboBox()
            self.main_mode.addItem(tr("別名で保存", "Save as new"), "new")
            self.main_mode.addItem(tr("上書き", "Overwrite"), "overwrite")
            self.main_mode.addItem(tr("読み込まない", "Skip"), "skip")
            self.main_mode.setToolTip(tr(
                "メイン設定はプロファイルとして複数持てます（default は常にあります）。",
                "Main settings are kept as profiles (default always exists)."))
            g.addWidget(self.main_mode, 0, 0)
            self.main_name = QLineEdit(self._unique_profile(source_name or "imported"))
            self.main_name.setToolTip(tr("新しいプロファイル名", "New profile name"))
            self.main_target = QComboBox()
            self.main_target.addItems(self._profiles.names())
            self.main_target.setCurrentText(self._profiles.active())
            self.main_target.setToolTip(tr("上書きするプロファイル", "Profile to overwrite"))
            g.addWidget(self.main_name, 0, 1)
            g.addWidget(self.main_target, 0, 1)
            self.switch_cb = QCheckBox(tr("切り替える", "Switch to it"))
            self.switch_cb.setChecked(True)
            self.switch_cb.setToolTip(tr(
                "読み込んだプロファイルを今の設定にします（画面を作り直します）。",
                "Make the imported profile current (the window is rebuilt)."))
            g.addWidget(self.switch_cb, 0, 2)
            lay.addLayout(g)
            self.main_mode.currentIndexChanged.connect(lambda *_a: self._sync_main())
            self._sync_main()

        # プリセット
        self.rows = []      # [(元の名前, QComboBox)]
        incoming = data.get("presets") or {}
        if incoming:
            if self.main_mode is not None:
                sep = QFrame()
                sep.setFrameShape(QFrame.HLine)
                lay.addWidget(sep)
            lay.addWidget(_section(tr("プリセット", "Presets")))
            grid = QGridLayout()
            grid.setColumnStretch(1, 1)
            hdr_l = QLabel(tr("読み込む", "Incoming"))
            hdr_r = QLabel(tr("行き先", "Into"))
            hdr_r.setToolTip(tr(
                "既存のプリセットを選ぶとそこへ上書き。新しい名前は直接入力。",
                "Pick an existing preset to overwrite it, or type a new name."))
            grid.addWidget(hdr_l, 0, 0)
            grid.addWidget(hdr_r, 0, 1)
            existing = ss.preset_names(sm)
            for r, name in enumerate(incoming.keys(), start=1):
                grid.addWidget(QLabel(name), r, 0)
                cb = QComboBox()
                cb.setEditable(True)
                cb.setInsertPolicy(QComboBox.NoInsert)
                cb.addItem(tr("同名で上書き", "Overwrite same name") if name in existing
                           else tr("同名で追加", "Add with same name"), SAME)
                cb.addItem(tr("読み込まない", "Skip"), SKIP)
                for ex in existing:
                    cb.addItem(ex, ex)
                cb.setCurrentIndex(0)
                cb.setMinimumWidth(dpx(200))
                grid.addWidget(cb, r, 1)
                self.rows.append((name, cb))
            lay.addLayout(grid)

        row = QHBoxLayout()
        row.addStretch(1)
        self.ok_btn = QPushButton(tr("読み込み", "Import"))
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._on_ok)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.clicked.connect(self.reject)
        row.addWidget(self.ok_btn)
        row.addWidget(cancel)
        lay.addLayout(row)
        self.result_info = None

    def _unique_profile(self, base):
        base = "".join(c for c in base if ss.valid_profile_name(c)) or "imported"
        names = set(self._profiles.names())
        n, i = base, 2
        while n in names:
            n = "%s_%d" % (base, i)
            i += 1
        return n

    def _sync_main(self):
        mode = self.main_mode.currentData()
        self.main_name.setVisible(mode == "new")
        self.main_target.setVisible(mode == "overwrite")
        self.switch_cb.setEnabled(mode != "skip")

    # ── 決めた内容 ──
    def preset_mapping(self):
        """{元の名前: 行き先 or None}"""
        out = {}
        for name, cb in self.rows:
            text = cb.currentText().strip()
            idx = cb.findText(text)
            data = cb.itemData(idx) if idx >= 0 else None
            if data == SKIP:
                out[name] = None
            elif data == SAME:
                out[name] = name
            else:
                out[name] = text or None
        return out

    def main_choice(self):
        """(mode, profile名, 切り替えるか)。mode は new/overwrite/skip/None。"""
        if self.main_mode is None:
            return (None, None, False)
        mode = self.main_mode.currentData()
        name = (self.main_name.text().strip() if mode == "new"
                else self.main_target.currentText() if mode == "overwrite" else None)
        return (mode, name, bool(mode != "skip" and self.switch_cb.isChecked()))

    def validate(self):
        mode, name, _sw = self.main_choice()
        if mode == "new":
            if not ss.valid_profile_name(name):
                return tr("プロファイル名に使えない文字があります", "Invalid profile name")
            if self._profiles.exists(name):
                return tr("同名のプロファイルがあります: %s",
                          "A profile with that name exists: %s") % name
        for src, dst in self.preset_mapping().items():
            if dst is not None and not dst.strip():
                return tr("行き先が空です: %s", "Empty destination: %s") % src
        dsts = [d for d in self.preset_mapping().values() if d]
        if len(dsts) != len(set(dsts)):
            return tr("同じ行き先が重なっています", "Two presets go to the same place")
        return None

    def apply(self):
        """読み込む。戻り値 {"main": (mode, name, switched), "presets": [...]}"""
        mode, name, switch = self.main_choice()
        switched = False
        if mode in ("new", "overwrite"):
            self._profiles.save(name, self._data["main"])
            if switch and name != self._profiles.active():
                switched = self._profiles.switch(name)
            elif name == self._profiles.active():
                switched = True          # 今のプロファイルへ当てた
        done = ss.apply_presets(self._sm, self._data.get("presets") or {},
                                self.preset_mapping())
        self.result_info = {"main": (mode, name, switched), "presets": done}
        return self.result_info

    def _on_ok(self):
        err = self.validate()
        if err:
            QMessageBox.warning(self, tr("読み込み", "Import"), err)
            return
        try:
            self.apply()
        except Exception as e:
            _swallow(e, "ui/settings_share_dialogs.py apply")
            QMessageBox.warning(self, tr("読み込み", "Import"),
                                tr("読み込めませんでした: %s", "Could not import: %s") % e)
            return
        self.accept()
