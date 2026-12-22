"""
リファレンスエディタ（2026-12-16 作り直し・ユーザー指示）
=========================================================
対象: «シーンを開く前に中身（リファレンス）を確かめて開きたい» 人。
右クリック › リファレンス の下から、選んだ .ma を対象に開く。

* 一覧: ロード・Namespace・ファイル・場所・変更（.ma のテキストを読むだけ。Maya 不要）
* 2026-12-18（ユーザー指示）: パス・Namespace は打った時点で一覧に当たる（«変更を保存» は無い）。
  ロード列のチェックとゴミ箱（削除の印）も同じ。«リセット» で全部の行をファイルの状態に戻す
* «上書き保存»: 印を付けた変更・削除をまとめて .ma に書く（元は .mfm_bak に残す）。ファイルを書き換えるのはこれだけ
* «開く»: エディタの状態で Maya に開き、エディタは残す（ファイルは保存しない）
* «開いて閉じる»: 同じく開いてエディタを閉じる／«閉じる»: エディタを閉じる。どれも保存しない
"""
import os
from pathlib import Path
from typing import List, Optional

from core.i18n import tr
from core import ma_refs
from core.compat import (
    Qt, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QToolButton, QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QMessageBox, QColor, QWidget, QCheckBox,
)
from ui.dialog_util import pick_open_file


def _tv():
    from core.theme_engine import qss_vars
    return qss_vars()


COLS = ("load", "ns", "file", "dir", "state")


def _trash_icon(color, size=16):
    """ゴミ箱のアイコン（絵文字は環境で出ないことがあるので描く）。"""
    from core.compat import QPixmap, QPainter, QIcon, QPen
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(2.4)
    p.setPen(pen)
    k = size * 2 / 32.0
    p.drawLine(int(7 * k), int(9 * k), int(25 * k), int(9 * k))          # ふた
    p.drawLine(int(13 * k), int(6 * k), int(19 * k), int(6 * k))         # 取っ手
    p.drawLine(int(13 * k), int(6 * k), int(13 * k), int(9 * k))
    p.drawLine(int(19 * k), int(6 * k), int(19 * k), int(9 * k))
    p.drawRoundedRect(int(9 * k), int(11 * k), int(14 * k), int(16 * k), 2 * k, 2 * k)   # 箱
    p.drawLine(int(14 * k), int(15 * k), int(14 * k), int(23 * k))
    p.drawLine(int(18 * k), int(15 * k), int(18 * k), int(23 * k))
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


class ReferenceEditor(QDialog):
    """run_open(code, label, path) は «Maya でこのコードを実行» する関数（MainWindow が渡す）。"""

    def __init__(self, parent=None, ma_file_path: Optional[str] = None, run_open=None):
        super().__init__(parent)
        from ui.dialog_util import apply_window_buttons as _awb
        _awb(self)
        self._path = ma_file_path or ""
        self._run_open = run_open
        self._ops: List[dict] = []
        self._discard_ok = False
        self._busy = None            # 保存中の表示（r161。ある間は閉じない）
        self.setMinimumSize(420, 300)
        self.resize(860, 520)
        self._build_ui()
        # 既定ボタン（Enter で押されるボタン）を作らない。無効時に強調色のまま文字が沈んで読めなくなるため
        for _b in self.findChildren(QPushButton):
            _b.setAutoDefault(False); _b.setDefault(False)
        self._load()

    # ── 画面 ───────────────────────────────────────────────────────
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        top = QHBoxLayout()
        self._reload_btn = QToolButton()
        self._reload_btn.setText("🔄")
        self._reload_btn.setAutoRaise(True)
        self._reload_btn.setToolTip(tr("ファイルから読み直す（ファイルに書いていない変更は消える）",
                                       "Reload from the file (unapplied changes are discarded)"))
        self._reload_btn.clicked.connect(self._reload_clicked)
        top.addWidget(self._reload_btn)
        self._file_label = QLabel("")
        top.addWidget(self._file_label, 1)
        self._count_label = QLabel("")
        self._count_label.setStyleSheet("color:%(on_surface_dim)s;" % _tv())
        top.addWidget(self._count_label)
        root.addLayout(top)

        self._table = QTableWidget(0, len(COLS))
        self._table.setHorizontalHeaderLabels([tr("ロード", "Load"), "Namespace", tr("ファイル", "File"),
                                               tr("場所", "Folder"), tr("変更", "Change")])
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().hide()
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.itemSelectionChanged.connect(self._on_select)
        self._table.itemChanged.connect(self._on_item_changed)
        root.addWidget(self._table, 1)

        g = QGridLayout()
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(4)
        g.addWidget(QLabel(tr("パス", "Path")), 0, 0, Qt.AlignRight)
        self._path_edit = QLineEdit()
        self._path_edit.textEdited.connect(self._edit_live)
        g.addWidget(self._path_edit, 0, 1)
        self._browse_btn = QToolButton()
        self._browse_btn.setText("…")
        self._browse_btn.setToolTip(tr("ファイルを選ぶ", "Choose a file"))
        self._browse_btn.clicked.connect(self._browse)
        g.addWidget(self._browse_btn, 0, 2)
        g.addWidget(QLabel("Namespace"), 1, 0, Qt.AlignRight)
        self._ns_edit = QLineEdit()
        self._ns_edit.textEdited.connect(self._edit_live)
        g.addWidget(self._ns_edit, 1, 1, 1, 2)
        root.addLayout(g)

        foot = QHBoxLayout()
        # 2026-12-18（ユーザー: «適用» で上書きされるのか分からない。状態を変えて開いてみたいだけの時の操作が
        # 分からない）: ファイルを書き換えるのは «上書き保存» だけ。«開く»・«開いて閉じる»・«閉じる» は保存しない
        self._apply_btn = QPushButton(tr("上書き保存", "Save to file"))
        self._apply_btn.setToolTip(tr("変更・削除をまとめて .ma に書き込む（ファイルを書き換える。元は .mfm_bak に残す）",
                                      "Write all changes and removals to the .ma (rewrites the file; the original is kept as .mfm_bak)"))
        self._apply_btn.clicked.connect(self._apply_to_file)
        foot.addWidget(self._apply_btn)
        # 2026-12-18（ユーザー指示）: リセットは全部の行をファイルの状態に戻す。上書き保存の横に置く
        self._reset_btn = QPushButton(tr("リセット", "Reset"))
        self._reset_btn.setToolTip(tr("全部の行をファイルの状態に戻す（ロード・パス・Namespace・削除の印）",
                                      "Put every row back to the file's state"))
        self._reset_btn.clicked.connect(self._reset_all)
        foot.addWidget(self._reset_btn)
        self._pending_label = QLabel("")
        self._pending_label.setStyleSheet("color:%s;" % _tv()["warning"])
        foot.addWidget(self._pending_label, 1)
        # 2026-12-18（ユーザー指示）: 開く／開いて閉じる／閉じる。どれもファイルは保存しない
        self._open_btn = QPushButton(tr("開く", "Open"))
        self._open_btn.setToolTip(tr("エディタの状態で Maya に開き、エディタは残す（ファイルは保存しない）",
                                     "Open in Maya with the editor's state and keep the editor (the file is not saved)"))
        self._open_btn.clicked.connect(lambda: self._open(close=False))
        self._open_close_btn = QPushButton(tr("開いて閉じる", "Open and close"))

        self._open_close_btn.setToolTip(tr("エディタの状態で Maya に開き、エディタを閉じる（ファイルは保存しない）",
                                           "Open in Maya with the editor's state and close the editor (the file is not saved)"))
        self._open_close_btn.clicked.connect(lambda: self._open(close=True))
        self._close_btn = QPushButton(tr("閉じる", "Close"))
        self._close_btn.setToolTip(tr("エディタを閉じる（ファイルは保存しない）", "Close the editor (the file is not saved)"))
        self._close_btn.clicked.connect(self._close_clicked)
        for b in (self._open_btn, self._open_close_btn, self._close_btn):
            foot.addWidget(b)
        root.addLayout(foot)

    # ── 読み込み ───────────────────────────────────────────────────
    def _load(self):
        self.setWindowTitle(tr("リファレンスエディタ", "Reference Editor")
                            + ("  —  " + Path(self._path).name if self._path else ""))
        self._file_label.setText(Path(self._path).name if self._path else "")
        self._file_label.setToolTip(self._path)
        entries = []
        if self._path and os.path.isfile(self._path):
            try:
                entries = ma_refs.parse_file(self._path)
            except Exception as e:
                QMessageBox.warning(self, tr("リファレンスエディタ", "Reference Editor"), str(e))
        self._ops = [{"node": e["node"], "orig_path": e["path"], "orig_namespace": e["namespace"],
                      "orig_loaded": e["loaded"], "path": e["path"], "namespace": e["namespace"],
                      "loaded": e["loaded"], "delete": False} for e in entries]
        self._fill()

    def _fill(self):
        self._table.blockSignals(True)
        self._table.setRowCount(len(self._ops))
        dim = QColor(_tv()["on_surface_dim"])
        err = QColor(_tv()["error"])
        for r, o in enumerate(self._ops):
            self._table.setItem(r, 0, QTableWidgetItem(""))
            self._table.setCellWidget(r, 0, self._load_cell(r, o))
            p = o["path"].replace("\\", "/")
            vals = (o["namespace"], p.rsplit("/", 1)[-1], p.rsplit("/", 1)[0] if "/" in p else "")
            for c, v in enumerate(vals, 1):
                it = QTableWidgetItem(v)
                it.setToolTip(o["path"] if c > 1 else v)
                if o["delete"]:
                    f = it.font()
                    f.setStrikeOut(True)
                    it.setFont(f)
                    it.setForeground(err)
                elif not o["loaded"]:
                    it.setForeground(dim)
                self._table.setItem(r, c, it)
            st = QTableWidgetItem(self._state_text(o))
            if o["delete"]:
                st.setForeground(err)
            self._table.setItem(r, 4, st)
        self._table.blockSignals(False)
        n = len(self._ops)
        ld = sum(1 for o in self._ops if o["loaded"] and not o["delete"])
        self._count_label.setText(tr("%d 件（ロード %d）", "%d (loaded %d)") % (n, ld))
        self._on_select()

    @staticmethod
    def _state_text(o):
        if o["delete"]:
            return tr("削除", "Remove")
        parts = []
        if o["path"] != o["orig_path"]:
            parts.append(tr("パス", "Path"))
        if o["namespace"] != o["orig_namespace"]:
            parts.append("NS")
        if o["loaded"] != o["orig_loaded"]:
            parts.append(tr("ロード", "Load") if o["loaded"] else tr("アンロード", "Unload"))
        return "・".join(parts)

    # ── 選択・編集 ─────────────────────────────────────────────────
    def _row(self):
        r = self._table.currentRow()
        return r if 0 <= r < len(self._ops) else -1

    def _on_select(self):
        r = self._row()
        o = self._ops[r] if r >= 0 else None
        for w in (self._path_edit, self._ns_edit):
            w.blockSignals(True)
        self._path_edit.setText(o["path"] if o else "")
        self._ns_edit.setText(o["namespace"] if o else "")
        for w in (self._path_edit, self._ns_edit):
            w.blockSignals(False)
        self._sync_buttons()

    def _sync_buttons(self, *_a):
        r = self._row()
        o = self._ops[r] if r >= 0 else None
        on = o is not None and not o["delete"]
        for w in (self._path_edit, self._ns_edit, self._browse_btn):
            w.setEnabled(on)
        pend = [x for x in self._ops if ma_refs.changed(x)]
        nd = sum(1 for x in pend if x["delete"])
        self._apply_btn.setEnabled(bool(pend))
        self._reset_btn.setEnabled(bool(pend))
        self._pending_label.setText(
            (tr("ファイル未保存: 変更 %d・削除 %d", "Not in the file: %d changed, %d removed") % (len(pend) - nd, nd))
            if pend else "")
        has_run = callable(self._run_open) and bool(self._path)
        self._open_btn.setEnabled(has_run)
        self._open_close_btn.setEnabled(has_run)

    def _on_item_changed(self, it):
        if it.column() != 0:
            return
        r = it.row()
        if 0 <= r < len(self._ops):
            self._ops[r]["loaded"] = it.checkState() == Qt.Checked
            self._refresh_row(r)

    def _refresh_row(self, r):
        self._fill()
        if 0 <= r < self._table.rowCount():
            self._table.selectRow(r)
        self._sync_buttons()

    def _browse(self):
        p, _ = pick_open_file(self, tr("リファレンスのファイル", "Reference file"), self._path_edit.text(),
                              "Maya (*.ma *.mb);;All (*)")
        if p:
            self._path_edit.setText(p.replace("\\", "/"))
            self._sync_buttons()

    def _load_cell(self, r, o):
        """ロード列: 読み込むかのチェックと、削除の印（🗑）。どちらも押した時点で一覧に当たる。"""
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(6, 0, 2, 0)
        h.setSpacing(2)
        cb = QCheckBox()
        cb.setChecked(bool(o["loaded"]))
        cb.setEnabled(not o["delete"])
        cb.setToolTip(tr("開く時に読み込む", "Load when opening"))
        # 一覧を作り直すとこの部品も消えるので、押した処理が終わってから当てる
        from core.compat import QTimer
        cb.toggled.connect(lambda on, rr=r: QTimer.singleShot(0, lambda: self._set_loaded(rr, on)))
        trash = QToolButton()
        trash.setIcon(_trash_icon(_tv()["error"] if o["delete"] else _tv()["on_surface_dim"]))
        trash.setAutoRaise(True)
        trash.setCheckable(True)
        trash.setChecked(bool(o["delete"]))
        trash.setToolTip(tr("削除の印（もう一度押すと取り消し）。«開く» ではファイルはそのままで外して開く／«上書き保存» で .ma から消える",
                            "Mark for removal (click again to undo). «Open» removes it in Maya only; «Save to file» removes it from the .ma"))
        trash.clicked.connect(lambda _c=False, rr=r: QTimer.singleShot(0, lambda: self._toggle_delete(rr)))
        h.addWidget(cb)
        h.addWidget(trash)
        w._cb, w._trash = cb, trash
        return w

    def _set_loaded(self, r, on):
        if 0 <= r < len(self._ops):
            self._ops[r]["loaded"] = bool(on)
            self._refresh_row(r)

    def _edit_live(self, *_a):
        """パス・Namespace は打った時点で一覧に当てる（«変更を保存» は無い。2026-12-18）。"""
        r = self._row()
        if r < 0 or self._ops[r]["delete"]:
            return
        o = self._ops[r]
        o["path"] = self._path_edit.text().strip() or o["orig_path"]
        o["namespace"] = self._ns_edit.text().strip()
        self._update_row_cells(r)
        self._sync_buttons()

    def _update_row_cells(self, r):
        """行の表示だけを直す（入力中の欄の文字やカーソルを動かさない）。"""
        o = self._ops[r]
        p = o["path"].replace("\\", "/")
        self._table.blockSignals(True)
        for c, v in ((1, o["namespace"]), (2, p.rsplit("/", 1)[-1]), (3, p.rsplit("/", 1)[0] if "/" in p else ""),
                     (4, self._state_text(o))):
            it = self._table.item(r, c)
            if it is not None:
                it.setText(v)
        self._table.blockSignals(False)

    def _reset_all(self):
        r = self._row()
        for o in self._ops:
            o.update(path=o["orig_path"], namespace=o["orig_namespace"], loaded=o["orig_loaded"], delete=False)
        self._refresh_row(r)

    def _reset_row(self):
        r = self._row()
        if r < 0:
            return
        o = self._ops[r]
        o.update(path=o["orig_path"], namespace=o["orig_namespace"], loaded=o["orig_loaded"], delete=False)
        self._refresh_row(r)

    def _toggle_delete(self, r=None):
        r = self._row() if r is None or isinstance(r, bool) else r
        if not (0 <= r < len(self._ops)):
            return
        self._ops[r]["delete"] = not self._ops[r]["delete"]
        self._refresh_row(r)

    # ── 適用・開く ─────────────────────────────────────────────────
    def _describe(self, pend):
        lines = []
        for o in pend:
            name = o["orig_namespace"] or o["node"]
            if o["delete"]:
                lines.append(tr("・削除: %s", "- Remove: %s") % name)
                continue
            if o["path"] != o["orig_path"]:
                lines.append(tr("・パス: %s → %s", "- Path: %s → %s") % (name, o["path"]))
            if o["namespace"] != o["orig_namespace"]:
                lines.append("・Namespace: %s → %s" % (name, o["namespace"]))
            if o["loaded"] != o["orig_loaded"]:
                lines.append((tr("・ロード: %s", "- Load: %s") if o["loaded"]
                              else tr("・アンロード: %s", "- Unload: %s")) % name)
        return "\n".join(lines)

    def _take_row_edit(self):
        """«変更を保存» を押していない行の入力も、開く・上書きの前に取り込む。"""
        return      # 入力は打った時点で当たる（2026-12-18）。呼び出し側の互換のため残す

    def _apply_to_file(self):
        self._take_row_edit()
        pend = [o for o in self._ops if ma_refs.changed(o)]
        if not pend or not self._path:
            return
        ret = QMessageBox.question(
            self, tr("上書き保存", "Save to file"),
            tr("%s を上書きして、次の変更を書き込みます。元のファイルは .mfm_bak に残します。\n\n%s",
               "Overwrite %s with these changes. The original is kept as .mfm_bak.\n\n%s")
            % (Path(self._path).name, self._describe(pend)),
            QMessageBox.Yes | QMessageBox.Cancel)
        if ret != QMessageBox.Yes:
            return
        # 2026-12-22（ユーザー指示「Reference エディタからの保存でチェックアウトに対応して
        # いない。保存という機能として他すべてが統一仕様である必要がある」）:
        # 上書き先が読み取り専用（Perforce で未チェックアウト等）なら、«シーンを保存»・
        # シーンクリーンアップと同じ窓で聞く（p4 fstat で状態を見て、チェックアウトして保存
        # ／書き込み可能にして保存／保存しない）。処置は MainWindow._ask_readonly_then。
        from core import save_target_guard as _sg
        if _sg.needs_fix(self._path):
            host = self._save_host()
            if host is not None:
                host._ask_readonly_then(
                    self._path, self._write_file,
                    note=tr("リファレンスの変更を書き込むため、このファイルを上書きします。",
                            "This file is overwritten to write the reference changes."),
                    cover=self)
                return
        self._write_file()

    def _save_host(self):
        """«読み取り専用の時に聞く» 窓を出せる親（MainWindow）。"""
        w = self.parent()
        while w is not None:
            if hasattr(w, "_ask_readonly_then"):
                return w
            w = w.parent()
        return None

    def _write_file(self):
        """書き込みは別スレッドで行い、その間は «保存中 34%» を重ねて操作を止める（r161、
        ユーザー報告 2026-12-22: 大きなシーンの保存中、固まって «応答なし» になっていた）。"""
        if self._busy is not None:
            return
        host = self._save_host()
        if host is None or not hasattr(host, "_run_bg"):
            try:
                ma_refs.apply_to_file(self._path, self._ops)
                self._written("")
            except Exception as e:
                self._written(str(e) or type(e).__name__)
            return
        from core import file_locks
        from ui.busy_overlay import BusyOverlay
        path, ops = self._path, [dict(o) for o in self._ops]
        name = tr("保存中", "Saving")
        token = file_locks.acquire([path], name)
        ov = self._busy = BusyOverlay(self, name, block=True)
        self.setWindowTitle("%s  —  %s" % (name, Path(path).name))

        def work():
            try:
                ma_refs.apply_to_file(path, ops, progress=lambda p: ov.set_state(pct=p))
                return ""
            except Exception as e:
                return str(e) or type(e).__name__

        def done(err):
            file_locks.release(token)
            self._busy = None
            ov.stop()
            self._written(err)
        host._run_bg(work, done)

    def _written(self, err: str):
        if err:
            self.setWindowTitle(tr("リファレンスエディタ", "Reference Editor") + "  —  " + Path(self._path).name)
            QMessageBox.critical(self, tr("上書き保存", "Save to file"),
                                 tr("保存できませんでした。元のファイルはそのままです。\n%s",
                                    "Could not save. The original file is unchanged.\n%s") % err)
            return
        self._load()
        host = self._save_host()
        try:
            host.statusBar().showMessage(tr("保存しました: %s", "Saved: %s") % Path(self._path).name)
        except AttributeError:
            pass

    def _open(self, close: bool):
        if not callable(self._run_open) or not self._path:
            return
        self._take_row_edit()
        msg = tr("現在のシーンに未保存の変更があります。\n破棄して開きますか？",
                 "The current scene has unsaved changes.\nDiscard and open?")
        code = ma_refs.open_code(self._path, list(self._ops), msg)
        self._run_open(code, tr("開く %s", "Open %s") % Path(self._path).name, self._path)
        if close:
            self._discard_ok = True
            self.close()

    def _reload_clicked(self):
        if any(ma_refs.changed(o) for o in self._ops):
            if QMessageBox.question(self, tr("読み直す", "Reload"),
                                    tr("ファイルに書いていない変更を破棄して読み直しますか？",
                                       "Discard the unapplied changes and reload?"),
                                    QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
                return
        self._load()

    def _close_clicked(self):
        """«閉じる»: 保存せずに閉じる（聞かない。2026-12-18 ユーザー指示）。"""
        self._discard_ok = True
        self.close()

    def reject(self):
        if self._busy is None:       # Esc でも保存中は閉じない
            super().reject()

    def closeEvent(self, ev):
        if self._busy is not None:   # 保存が終わるまで閉じない
            ev.ignore()
            return
        if not self._discard_ok and any(ma_refs.changed(o) for o in self._ops):
            if QMessageBox.question(self, tr("閉じる", "Close"),
                                    tr("ファイルに書いていない変更があります。破棄して閉じますか？",
                                       "There are unapplied changes. Discard them and close?"),
                                    QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
                ev.ignore()
                return
        super().closeEvent(ev)

    # 古い呼び出し（テスト等）との互換
    @staticmethod
    def _parse_ma_file(path: str):
        class _E:
            def __init__(s, d):
                s.ref_node = d["node"] or Path(d["path"]).stem + "RN"
                s.path, s.namespace, s.loaded = d["path"], d["namespace"], d["loaded"]
        return [_E(d) for d in ma_refs.parse_file(path)]
