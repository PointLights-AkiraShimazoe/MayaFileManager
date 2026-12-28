# -*- coding: utf-8 -*-
"""
DCC からの保存／書き出しダイアログ（r70）
==========================================

- 右クリック「シーンを保存」「選択を書き出し」から開く。
- ファイル名欄（選択中ファイルがあればその名前を初期値、拡張子を除いて選択）。
- 拡張子プルダウン: 「Optional（任意）」＋ DCC が扱える形式（core/dcc_save）。
  形式を選ぶとファイル名の拡張子を自動で差し替える。「Optional」の時は
  ファイル名に打った拡張子で形式を判定する。
- 拡張子ごとのオプションを同じダイアログに表示し、値は設定 `save_options`
  （{dcc: {ext: {key: value}}}）に記憶。直近の形式は `save_last_ext`。
- 見た目は theme_engine の QSS に従う（色の直書きはしない）。
"""

import os

from core.compat import (
    Qt, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QComboBox, QCheckBox, QPushButton, QGroupBox, QMessageBox,
)
from core.diag import swallow as _swallow
from core.i18n import tr, current_lang
from core.own_theme import qss_vars as _qv
from core.ui_scale import dcss, dpx, fit_minimum
from core import dcc_save

_DEFAULT_EXT = {"maya": ".ma", "blender": ".blend"}


class SaveDialog(QDialog):
    """mode: "save"（シーンを保存）/ "export"（選択を書き出し）。"""

    def __init__(self, dcc: str, mode: str, folder: str, initial_name: str = "",
                 sm=None, parent=None, initial_is_selection=None, extra_exts=None):
        """initial_is_selection:
        initial_name が «ユーザーがブラウザで選んだファイル» 由来なら True。
        «接続中のシーン名» のような補完値なら False（r146）。
        None の時は従来どおり «名前があれば選択とみなす»（古い呼び出し互換）。"""
        super().__init__(parent)
        self._picked = (bool(initial_name) if initial_is_selection is None
                        else bool(initial_is_selection))
        self._dcc = "blender" if dcc == "blender" else "maya"
        self._mode = "export" if mode == "export" else "save"
        # 2026-12-17: 接続中の Maya のツールで増える書き出し形式（例: mGear の .sgt）
        self._extra_exts = [e.lower() for e in (extra_exts or []) if self._mode == "export"]
        self._exts = dcc_save.exts_for(self._dcc) + [e for e in self._extra_exts
                                                     if e not in dcc_save.exts_for(self._dcc)]
        self._folder = folder or ""
        self._sm = sm
        self._opt_widgets = {}          # key -> widget
        self._opt_labels = {}           # key -> 見出しの QLabel（プリセット選択時に灰色にする）
        self._opt_ext = None            # 現在オプションを表示している拡張子
        # r157: 接続中の Maya の FBX 書き出しプリセット。None=未取得（読み込み中）、
        # [] 以上=取得済み。取れなかった時は _fbx_failed=True。
        self._fbx_presets = None
        self._fbx_failed = False
        self._fbx_combo = None
        self._result_path = ""
        self._result_opts = {}
        self._archived_as = ""      # r140: 退避したファイル名
        self._incr_available = False  # r140: インクリメンタルを出すか
        app = "Blender" if self._dcc == "blender" else "Maya"
        self.setWindowTitle("%s: %s" % (
            app, tr("選択を書き出し", "Export Selection") if self._mode == "export"
            else tr("シーンを保存", "Save Scene")))
        fit_minimum(self, 560)
        from ui.dialog_util import apply_window_buttons as _awb
        _awb(self)   # r146: ✕ を必ず押せる状態にする
        self._build(initial_name)

    # ── UI ─────────────────────────────────────────────────────────────
    def _build(self, initial_name: str):
        root = QVBoxLayout(self)
        root.setContentsMargins(dpx(12), dpx(10), dpx(12), dpx(10))
        root.setSpacing(dpx(8))

        grid = QGridLayout()
        grid.setHorizontalSpacing(dpx(8))
        grid.setVerticalSpacing(dpx(6))
        grid.addWidget(QLabel(tr("保存先:", "Folder:")), 0, 0)
        folder_lbl = QLabel(self._folder)
        folder_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        folder_lbl.setWordWrap(True)
        grid.addWidget(folder_lbl, 0, 1, 1, 2)

        grid.addWidget(QLabel(tr("ファイル名:", "File name:")), 1, 0)
        self._name_edit = QLineEdit()
        self._name_edit.textChanged.connect(self._on_name_changed)
        grid.addWidget(self._name_edit, 1, 1)

        self._ext_combo = QComboBox()
        self._ext_combo.addItem(tr("Optional（任意）", "Optional (auto)"), dcc_save.AUTO_EXT)
        for e in self._exts:
            self._ext_combo.addItem(e, e)
        self._ext_combo.setMinimumWidth(dpx(150))
        grid.addWidget(self._ext_combo, 1, 2)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        # r146: どのルールが効いているかをその場に出す
        self._auto_lbl = QLabel("")
        self._auto_lbl.setObjectName("mfmSaveAutoRule")
        self._auto_lbl.setWordWrap(True)
        try:
            v = _qv()
            self._auto_lbl.setStyleSheet(
                dcss("color:%s;font-size:%spx;" % (v["on_surface_dim"], v["label_px"])))
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _build(auto label style)")
        root.addWidget(self._auto_lbl)

        # r140: ルール側でインクリメンタルセーブが ON の時だけ出す。
        from core.compat import QCheckBox as _QCheckBox
        self._incr_cb = _QCheckBox(
            tr("インクリメンタルセーブ", "Incremental save"))
        self._incr_cb.setToolTip(tr(
            "既存の最新ファイルを v??? へ退避してから、\n"
            "最新表記の名前で保存します。",
            "Archives the current latest file as v??? and saves this one\n"
            "under the latest label."))
        self._incr_cb.toggled.connect(lambda _v=False: self._refresh_auto_name())
        root.addWidget(self._incr_cb)

        self._opt_box = QGroupBox(tr("オプション", "Options"))
        self._opt_layout = QGridLayout(self._opt_box)
        self._opt_layout.setHorizontalSpacing(dpx(8))
        self._opt_layout.setVerticalSpacing(dpx(4))
        root.addWidget(self._opt_box)

        self._preview = QLabel()
        self._preview.setObjectName("mfmDupPreview")
        self._preview.setWordWrap(True)
        root.addWidget(self._preview)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self._ok = QPushButton(tr("書き出し", "Export") if self._mode == "export"
                               else tr("保存", "Save"))
        self._ok.setDefault(True)
        self._ok.clicked.connect(lambda _c=False: self._on_accept())
        btns.addWidget(self._ok)
        root.addLayout(btns)

        # 初期値: 自動命名 > 選択ファイル名 > 直近の形式 > DCC 既定
        # r119d: 自動命名は «設定するだけで何も起きない» 機能だった
        # （apply_auto_name に呼び出し元が無かった）。ここで繋ぐ。
        name = os.path.basename(initial_name or "")
        # r145: 自動命名は «拡張子なしの名前» を返す。拡張子は、選んでいた
        # ファイル／直近の形式／DCC 既定の順で決める（下の分岐がやる）。
        auto = self._auto_name_suggestion(self._picked)
        if auto:
            keep = os.path.splitext(name)[1]
            name = auto + keep
        ext = os.path.splitext(name)[1].lower()
        if ext not in self._exts:
            last = self._remembered_ext()
            ext = last if last in self._exts else _DEFAULT_EXT[self._dcc]
            name = (os.path.splitext(name)[0] if name else "") + ext
        # r86: コンボの既定は «Optional（任意）»（＝index 0、ユーザー指示）。
        # 拡張子はファイル名側（name）に入っているので、この既定のままでも
        # 保存される形式は変わらない（effective_ext がファイル名から判定する）。
        self._incr_available = self.incremental_available()
        self._incr_cb.setVisible(self._incr_available)
        # 2026-12-12（動画の撮影中に発見）: ルールが ON の時、名前は最新表記（cur）で
        # 提案するのにスイッチが OFF のままだった。そのまま保存すると既存の cur を
        # 退避せずに上書きしてしまう。スイッチは名前と揃えて最初から ON にする。
        self._incr_cb.blockSignals(True)
        self._incr_cb.setChecked(self._incr_available)
        self._incr_cb.blockSignals(False)
        try:
            self._auto_lbl.setText(self._auto_rule_text())
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _build(auto label)")
        self._ext_combo.setCurrentIndex(0)
        self._ext_combo.currentIndexChanged.connect(self._on_ext_changed)
        self._name_edit.setText(name)
        self._rebuild_options(self.effective_ext())
        stem = os.path.splitext(name)[0]
        self._name_edit.setSelection(0, len(stem))
        self._name_edit.setFocus()

    # ── 拡張子 ───────────────────────────────────────────────────────────
    def selected_ext(self) -> str:
        """プルダウンの選択（AUTO_EXT または拡張子）。"""
        return self._ext_combo.currentData() or dcc_save.AUTO_EXT

    def effective_ext(self) -> str:
        """実際に使う拡張子。Optional の時はファイル名の拡張子（無ければ DCC 既定）。"""
        sel = self.selected_ext()
        if sel != dcc_save.AUTO_EXT:
            return sel
        name = self._name_edit.text().strip()
        typed = os.path.splitext(name)[1].lower()
        if not typed and name.startswith("."):
            # 名前が未入力で «.fbx» だけの状態（＝直近の形式が入っている）。
            # splitext は先頭ドットを «隠しファイル名» と見なし拡張子を返さない
            # ため、ここで拾う（r86: 既定を Optional にしたので必須）。
            if name.lower() in self._exts:
                typed = name.lower()
        if typed in self._exts:
            return typed
        if typed:
            return typed        # 未知の拡張子はそのまま尊重する
        # 拡張子が無い名前 → 直近に使った形式 → DCC 既定（r86）。
        # コンボの既定を Optional にしたので、ここで «記憶» を効かせないと
        # 「前回 FBX で書き出したのに .ma になる」事故になる。
        last = self._remembered_ext()
        if last in self._exts:
            return last
        return _DEFAULT_EXT[self._dcc]

    def _on_ext_changed(self, _idx: int):
        sel = self.selected_ext()
        if sel != dcc_save.AUTO_EXT:
            # ファイル名の拡張子を選択した形式へ自動で差し替える。
            # 既知の拡張子だけを外す（chr_A.v012 のような «.» 付きの名前は保持）。
            name = self._name_edit.text().strip()
            stem, cur = os.path.splitext(name)
            base = stem if cur.lower() in self._exts else name
            new = base + sel
            if new != name:
                self._name_edit.blockSignals(True)
                self._name_edit.setText(new)
                self._name_edit.blockSignals(False)
        self._rebuild_options(self.effective_ext())

    def _on_name_changed(self, _text: str):
        if self.selected_ext() == dcc_save.AUTO_EXT:
            self._rebuild_options(self.effective_ext())
        else:
            self._update_preview()

    # ── オプション ─────────────────────────────────────────────────────
    def _rebuild_options(self, ext: str):
        if ext == self._opt_ext:
            self._update_preview()
            return
        self._store_current_options()
        self._opt_ext = ext
        while self._opt_layout.count():
            item = self._opt_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._opt_widgets = {}
        self._opt_labels = {}
        self._fbx_combo = None
        defs = dcc_save.options_for(self._dcc, ext)
        saved = self._saved_options(ext)
        top = 0
        if self._dcc == "maya" and ext == ".fbx":
            # r157（島添さん指示 2026-11-28）: 接続中の Maya の FBX プリセットで書き出せる
            self._build_fbx_preset_row(saved.get("preset", ""))
            top = 1
        if not defs:
            known = ext in self._exts
            lbl = QLabel(tr("この形式にオプションはありません", "No options for this format")
                         if known else
                         tr("未対応の拡張子です: %s", "Unsupported extension: %s") % (ext or "-"))
            self._opt_layout.addWidget(lbl, 0, 0, 1, 2)
        for row, d in enumerate(defs, start=top):
            key, ja, en, typ, default = d[0], d[1], d[2], d[3], d[4]
            label = ja if current_lang() == "ja" else en
            val = saved.get(key, default)
            if typ == "bool":
                w = QCheckBox(label)
                w.setChecked(bool(val))
                self._opt_layout.addWidget(w, row, 0, 1, 2)
            elif typ == "choice":
                w = QComboBox()
                for c in d[5]:
                    w.addItem(str(c), c)
                i = w.findData(val)
                w.setCurrentIndex(i if i >= 0 else 0)
                lb = QLabel(label + ":")
                self._opt_labels[key] = lb
                self._opt_layout.addWidget(lb, row, 0)
                self._opt_layout.addWidget(w, row, 1)
            else:
                w = QLineEdit(str(val))
                lb = QLabel(label + ":")
                self._opt_labels[key] = lb
                self._opt_layout.addWidget(lb, row, 0)
                self._opt_layout.addWidget(w, row, 1)
            self._opt_widgets[key] = w
        self._opt_box.setTitle(tr("オプション（%s）", "Options (%s)") % (ext or "-"))
        self._apply_fbx_preset_state()
        self._update_preview()

    # ── FBX プリセット（r157）───────────────────────────────────────────
    def _build_fbx_preset_row(self, saved_path: str):
        cb = QComboBox()
        cb.setObjectName("fbxPreset")
        cb.addItem(tr("なし（下の設定）", "None (settings below)"), "")
        if self._fbx_presets is None and not self._fbx_failed:
            cb.addItem(tr("読み込み中…", "Loading…"), None)
            cb.model().item(1).setEnabled(False)
            cb.setToolTip(tr("接続中の Maya からプリセットを読み込んでいます",
                             "Reading presets from the connected Maya"))
        elif self._fbx_failed:
            cb.setToolTip(tr("接続中の Maya からプリセットを読めませんでした（Maya に接続すると選べます）",
                             "Could not read presets from the connected Maya (connect to Maya to choose one)"))
        else:
            for name, path, src in self._fbx_presets:
                cb.addItem(name if src != "maya" else "%s (Maya)" % name, path)
                cb.setItemData(cb.count() - 1, path, Qt.ToolTipRole)
            cb.setToolTip(tr("接続中の Maya の FBX 書き出しプリセット。選ぶと、その設定で書き出します",
                             "FBX export presets of the connected Maya. The export uses the chosen preset"))
        # 前回のプリセット: パスが同じもの、無ければ名前が同じもの（Maya の版が変わってもよい）
        idx = cb.findData(saved_path) if saved_path else -1
        if idx < 0 and saved_path:
            stem = os.path.splitext(os.path.basename(saved_path))[0]
            for i in range(cb.count()):
                d = cb.itemData(i)
                if d and os.path.splitext(os.path.basename(str(d)))[0] == stem:
                    idx = i
                    break
        cb.setCurrentIndex(idx if idx >= 0 else 0)
        cb.currentIndexChanged.connect(lambda _i=0: self._apply_fbx_preset_state())
        self._fbx_combo = cb
        self._fbx_saved = saved_path
        self._opt_layout.addWidget(QLabel(tr("プリセット:", "Preset:")), 0, 0)
        self._opt_layout.addWidget(cb, 0, 1)

    def fbx_preset(self) -> str:
        cb = self._fbx_combo
        if cb is None:
            return ""
        return cb.currentData() or ""

    def _apply_fbx_preset_state(self):
        """プリセットを選んでいる間は、個別の設定を灰色にする（プリセットが全部決める）。"""
        on = bool(self.fbx_preset())
        for key, w in self._opt_widgets.items():
            w.setEnabled(not on)
            lb = self._opt_labels.get(key)
            if lb is not None:
                lb.setEnabled(not on)

    def set_fbx_presets(self, presets):
        """接続中の Maya から取ったプリセット一覧を入れる（None は取れなかった）。"""
        self._fbx_presets = list(presets) if presets is not None else []
        self._fbx_failed = presets is None
        if self._dcc == "maya" and self._opt_ext == ".fbx":
            keep = self.fbx_preset() or getattr(self, "_fbx_saved", "")
            cur = self.current_options()
            cur["preset"] = keep
            ext, self._opt_ext = self._opt_ext, None
            if self._sm is not None:
                allopts = dict(self._sm.get("save_options", {}) or {})
                per = dict(allopts.get(self._dcc) or {})
                per[ext] = cur
                allopts[self._dcc] = per
                self._sm.set("save_options", allopts, save=False)
            self._opt_widgets = {}
            self._rebuild_options(ext)
            if self._sm is None and keep and self._fbx_combo is not None:
                i = self._fbx_combo.findData(keep)
                if i >= 0:
                    self._fbx_combo.setCurrentIndex(i)

    def current_options(self) -> dict:
        out = {}
        defs = {d[0]: d for d in dcc_save.options_for(self._dcc, self._opt_ext or "")}
        for key, w in self._opt_widgets.items():
            typ = defs.get(key, (None, None, None, "bool"))[3]
            if isinstance(w, QCheckBox):
                out[key] = bool(w.isChecked())
            elif isinstance(w, QComboBox):
                out[key] = w.currentData()
            elif typ == "int":
                try:
                    out[key] = int(w.text())
                except ValueError:
                    out[key] = defs[key][4]
            else:
                out[key] = w.text()
        if self._fbx_combo is not None:
            out["preset"] = self.fbx_preset()
        return out

    def _saved_options(self, ext: str) -> dict:
        if self._sm is None:
            return {}
        allopts = self._sm.get("save_options", {}) or {}
        return dict((allopts.get(self._dcc) or {}).get(ext) or {})

    def _store_current_options(self):
        """表示中の形式のオプションを設定へ（保存はダイアログ確定時）。"""
        if self._sm is None or not self._opt_ext or not self._opt_widgets:
            return
        allopts = dict(self._sm.get("save_options", {}) or {})
        per = dict(allopts.get(self._dcc) or {})
        per[self._opt_ext] = self.current_options()
        allopts[self._dcc] = per
        self._sm.set("save_options", allopts, save=False)

    def _remembered_ext(self) -> str:
        if self._sm is None:
            return ""
        d = self._sm.get("save_last_ext", {}) or {}
        return (d.get(self._dcc) or {}).get(self._mode, "") or ""

    # ── 結果 ────────────────────────────────────────────────────────────
    def _update_preview(self):
        p = self.path()
        if not os.path.basename(p) or os.path.basename(p).startswith("."):
            self._preview.setText(tr("ファイル名を入力してください", "Enter a file name"))
            self._ok.setEnabled(False)
            return
        self._ok.setEnabled(True)
        exists = os.path.isfile(p)
        note = tr("  （既存: 上書きします）", "  (exists: will overwrite)") if exists else ""
        # 2026-12-12: インクリメンタルセーブで最新ファイルへ保存する時は、上書きではなく
        # «今の最新を番号付きで退避してから保存» なので、そう書く（上書きの確認も出さない）。
        arch = self._incremental_archive_name(p)
        if arch:
            note = tr("  （今の最新は %s へ退避してから保存）",
                      "  (the current latest is kept as %s first)") % arch
        self._preview.setText("→ %s%s" % (p, note))

    def _incremental_archive_name(self, p=None) -> str:
        """インクリメンタルセーブで、保存先が今の最新ファイルなら退避先の名前。違えば ""。"""
        if not self.incremental_on():
            return ""
        from core import auto_name as _an
        rule, values = self._auto_rule()
        if not rule:
            return ""
        try:
            latest, dst = _an.archive_target(self._folder, rule, values)
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _incremental_archive_name")
            return ""
        p = p if p is not None else self.path()
        if not latest or os.path.normcase(os.path.basename(p)) != os.path.normcase(latest):
            return ""
        return dst

    def path(self) -> str:
        name = self._name_edit.text().strip()
        if not name:
            return ""
        ext = self.effective_ext()
        if self.selected_ext() != dcc_save.AUTO_EXT and not name.lower().endswith(ext):
            name = os.path.splitext(name)[0] + ext
        elif not os.path.splitext(name)[1]:
            name = name + ext
        return os.path.join(self._folder, name)

    def _on_accept(self):
        p = self.path()
        if not p:
            return
        ext = os.path.splitext(p)[1].lower()
        if ext not in self._exts:
            QMessageBox.warning(self, self.windowTitle(),
                                tr("未対応の拡張子です: %s", "Unsupported extension: %s") % ext)
            return
        if os.path.isfile(p) and not self._incremental_archive_name(p):
            ret = QMessageBox.question(
                self, self.windowTitle(),
                tr("%s は既に存在します。上書きしますか？", "%s already exists. Overwrite?")
                % os.path.basename(p), QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ret != QMessageBox.Yes:
                return
        # r140: インクリメンタルセーブは «保存が確定した時だけ» 退避する。
        # 退避は複製なので、この後の保存が失敗しても元の内容は残る。
        if self.incremental_on():
            dst, err = self._archive_for_incremental()
            if err is not None:
                QMessageBox.warning(
                    self, self.windowTitle(),
                    tr("既存の最新ファイルを退避できませんでした。\n%s",
                       "Could not archive the existing latest file.\n%s") % err)
                return
            if dst:
                self._archived_as = dst
        self._result_path = p
        self._result_opts = self.current_options()
        self._store_current_options()
        if self._sm is not None:
            d = dict(self._sm.get("save_last_ext", {}) or {})
            per = dict(d.get(self._dcc) or {})
            per[self._mode] = ext
            d[self._dcc] = per
            self._sm.set("save_last_ext", d, save=True)   # save_options も同時に永続化
        self.accept()

    # ── 自動命名（r140: 階層型）─────────────────────
    def _auto_rule(self):
        """この保存先に効くルール (rule, values)。無ければ (None, {})。"""
        rule, values, _src = self._auto_rule_full()
        return rule, values

    def _auto_rule_full(self):
        """(rule, values, 出所のプリセット名)。無ければ (None, {}, "")。"""
        if self._sm is None or not self._folder:
            return None, {}, ""
        try:
            return self._sm.resolve_auto_name_rule(self._folder)
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _auto_rule")
            return None, {}, ""

    def _auto_rule_text(self) -> str:
        """«今どのルールが効いているか» の 1 行（r146）。

        ユーザー報告 2026-10-11「命名ルールが意味がわからない壊れ方をしています」。
        壊れていた原因（下の _auto_name_suggestion 参照）とは別に、
        **効いているのか効いていないのかが画面から読み取れない** のが
        «意味がわからない» を増幅していた。当たったルールと拾った値、
        当たらなかった時はその旨を、その場に出す。"""
        from core import auto_name as _an
        rule, values, src = self._auto_rule_full()
        if not rule:
            return tr("自動命名: このフォルダに合うルールはありません",
                      "Auto-naming: no rule matches this folder")
        pairs = ", ".join("%s=%s" % (k, v) for k, v in sorted(values.items()))
        head = tr("自動命名: %s", "Auto-naming: %s") % (src or tr("（無名）", "(unnamed)"))
        body = _an.stem_template(rule)
        if pairs:
            return "%s  /  %s  /  %s" % (head, body, pairs)
        return "%s  /  %s" % (head, body)

    def incremental_available(self) -> bool:
        """ルール側でインクリメンタルセーブが ON か（オプションを出すか）。"""
        from core import auto_name as _an
        rule, _v = self._auto_rule()
        return bool(rule) and _an.ver_settings(rule)["incremental"]

    def incremental_on(self) -> bool:
        """今回の保存でインクリメンタルセーブを使うか。

        r140b: 判定に isVisible() を使わない。子ウィジェットの可視性は
        親がまだ show() されていないと False なので、«出すつもりかどうか» とは
        別物だった（実機でダイアログを開く前の判定が常に外れていた）。"""
        cb = getattr(self, "_incr_cb", None)
        return bool(self._incr_available and cb is not None and cb.isChecked())

    def _auto_name_suggestion(self, had_selection: bool) -> str:
        """提案するファイル名（**拡張子なし**）。口を出さない時は ""。

        r140（ユーザー指示 2026-10-08）:
          「インクリメンタルセーブのスイッチが ON になっていなければ、
            選択しているファイル名が表示されるだけで OK です。何も選ばずで
            保存とした場合か、インクリメンタルセーブのスイッチが ON に
            なっているのみでの挙動となります。」
        """
        from core import auto_name as _an
        rule, values = self._auto_rule()
        if not rule:
            return ""
        incr = _an.ver_settings(rule)["incremental"]
        if had_selection and not incr:
            return ""              # 選んだファイル名をそのまま出す
        try:
            return _an.suggest_name(self._folder, rule, values, incr)
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _auto_name_suggestion")
            return ""

    def _refresh_auto_name(self):
        """インクリメンタルの入/切で {ver} の扱いが変わるので名前を付け直す。"""
        from core import auto_name as _an
        rule, values = self._auto_rule()
        if not rule:
            return
        try:
            name = _an.suggest_name(self._folder, rule, values,
                                    self.incremental_on())
        except Exception as _e:
            _swallow(_e, "ui/save_dialog.py _refresh_auto_name")
            return
        if not name:
            return
        # r145: 提案は拡張子を持たない。今ついている拡張子を保つ
        # （無ければ選択中の形式を付ける）。
        cur_ext = os.path.splitext(self._name_edit.text().strip())[1]
        if not cur_ext:
            cur_ext = self.effective_ext() or ""
        name = name + cur_ext
        self._name_edit.blockSignals(True)
        self._name_edit.setText(name)
        self._name_edit.blockSignals(False)
        self._on_name_changed(name)

    def _archive_for_incremental(self):
        """保存の直前に、既存の最新ファイルを «次の番号» へ退避する。

        どのファイルを選んでいても、合致する最新バージョンを v??? へ送り、
        最新（cur）が書き換わる。返り値は (退避先の名前, 例外)。"""
        from core import auto_name as _an
        rule, values = self._auto_rule()
        if not rule:
            return "", None
        return _an.archive_latest(self._folder, rule, values)

    def result_path(self) -> str:
        return self._result_path

    def result_options(self) -> dict:
        return dict(self._result_opts)

    def dcc_code(self) -> str:
        """DCC へ送る Python コード（確定後に呼ぶ）。"""
        if self._dcc == "maya" and os.path.splitext(self._result_path)[1].lower() in self._extra_exts:
            from core import dcc_tool_actions as dta
            act = dta.export_action(os.path.splitext(self._result_path)[1])
            if act is not None:
                return dta.run_code(act, [self._result_path])
        fn = dcc_save.blender_code if self._dcc == "blender" else dcc_save.maya_code
        return fn(self._result_path, self._mode, self._result_opts)
