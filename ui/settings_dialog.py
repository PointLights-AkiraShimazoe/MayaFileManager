"""
Settings Dialog
===============
タブ構成の設定ダイアログ。SettingsManager を直接読み書きする。

タブ
----
1. 一般           – テーマ、クリック動作、表示設定
2. ブラウザ       – カラム深度、サムネイルサイズ、ソート、フィルタ拡張子
3. 履歴・ブックマーク – 保持件数、共通/バージョン別切替
4. Maya           – 起動引数、デフォルトバージョン
5. 自動命名       – ディレクトリ別ルール一覧と編集
6. 右クリック     – «ユーザー» メニュー（拡張子・名前・実行先・Python。2026-12-16）
"""

from typing import Dict, List

from core.i18n import lang_items, saved_mode, tr  # r118
from core import autostart, ui_scale
from core.line_icons import face
from ui.segmented import SegmentedSwitch
from core.own_theme import qss_vars
from core.ui_scale import dcss, dpx, fit_minimum, fit_resize, undpx

from ui.dialog_util import pick_directory  # r145
from core.compat import (
    Qt, Signal, QDialog, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFormLayout, QLabel, QPushButton, QToolButton, QLineEdit, QComboBox,
    QCheckBox, QSpinBox, QListWidget, QListWidgetItem, QTabWidget, QFrame,
    QMessageBox,
)


# ---------------------------------------------------------------------------
# Helper widgets
# ---------------------------------------------------------------------------

def _tv():
    """テーマトークン（色・形状・書体）。**遅延 import** すること。
    トップレベルで core.theme_engine から名前を取り込むと、Maya 内の
    ホットリロードや部分再読込で «partially initialized module» に当たり
    ImportError（cannot import name 'qss_vars'）になる（r82 で実害）。"""
    return qss_vars()


class _HLine(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.HLine)
        self.setFrameShadow(QFrame.Sunken)


class _SectionLabel(QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        f = self.font()
        f.setBold(True)
        self.setFont(f)
        self.setObjectName("heading")


class ExtensionListWidget(QWidget):
    """
    QListWidget でファイル拡張子のオン/オフを管理するミニウィジェット。
    """
    def __init__(self, extensions: List[str], parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(dpx(4))

        self._list = QListWidget()
        self._list.setMaximumHeight(dpx(160))
        for ext in extensions:
            item = QListWidgetItem(ext)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self._list.addItem(item)
        layout.addWidget(self._list)

        add_row = QHBoxLayout()
        self._add_edit = QLineEdit()
        self._add_edit.setPlaceholderText(".usd")
        self._add_edit.setFixedWidth(dpx(80))
        add_row.addWidget(self._add_edit)
        add_btn = QPushButton(tr("追加", "Add"))
        add_btn.clicked.connect(self._add_ext)
        add_row.addWidget(add_btn)
        del_btn = QPushButton(tr("削除", "Delete"))
        del_btn.clicked.connect(self._del_selected)
        add_row.addWidget(del_btn)
        add_row.addStretch()
        layout.addLayout(add_row)

    def _add_ext(self):
        ext = self._add_edit.text().strip()
        if ext and not ext.startswith("."):
            ext = "." + ext
        if ext:
            item = QListWidgetItem(ext)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self._list.addItem(item)
            self._add_edit.clear()

    def _del_selected(self):
        for item in self._list.selectedItems():
            self._list.takeItem(self._list.row(item))

    def get_extensions(self) -> List[str]:
        return [
            self._list.item(i).text()
            for i in range(self._list.count())
            if self._list.item(i).checkState() == Qt.Checked
        ]

    def set_extensions(self, extensions: List[str]):
        self._list.clear()
        for ext in extensions:
            item = QListWidgetItem(ext)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            self._list.addItem(item)


# ---------------------------------------------------------------------------
# Auto-naming rule editor (embedded in settings tab)
# ---------------------------------------------------------------------------

class _ElideLabel(QLabel):
    """長い文字列を中ほどで «…» にして 1 行に収めるラベル（text() は全文のまま）。
    見出しの文字が長いと右のボタンが窓の外へ押し出され、アイコンが見えなかった
    （ユーザー報告 2026-12-11: «開いた時に文字列しか見えず、何も出来ないと思う»）。"""

    def minimumSizeHint(self):
        sh = super().minimumSizeHint()
        sh.setWidth(0)
        return sh

    def sizeHint(self):
        sh = super().sizeHint()
        sh.setWidth(min(sh.width(), dpx(200)))
        return sh

    def paintEvent(self, _ev):
        from core.compat import QPainter
        p = QPainter(self)
        fm = self.fontMetrics()
        r = self.contentsRect()
        txt = fm.elidedText(self.text(), Qt.ElideMiddle, r.width())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(r, int(Qt.AlignVCenter | Qt.AlignLeft), txt)
        p.end()


def _rule_icon(kind, size=16):
    """見出しのボタンのアイコン（線で描く。フォントの記号は環境で欠けたり形が崩れる）。
    kind: "open"（▼ 開いている）/ "closed"（▶ 畳んでいる）/ "copy" / "close"。"""
    from core.line_icons import icon
    return icon({"open": "down", "closed": "chevron_right"}.get(kind, kind), size)



class AutoNamingRuleRow(QFrame):
    """自動命名ルール 1 件（r140: 階層型）。

    ユーザー指示 2026-10-08 の例::

        ルート   D:/Work/SampleProject/
        対象階層 {Group}/{Set}/n{Item}/
        ファイル名 {Group}_{Set}_{Item}_{ver}   ← 拡張子は書かない

    変数は固定で持たない。対象階層に書いた ``{...}`` がそのまま変数になり、
    ファイル名側はそれを参照する。``{ver}`` だけが特別で、下の ver 設定を持つ。
    """

    remove_requested = Signal(object)
    duplicate_requested = Signal(object)     # r146: この規則を複製

    def __init__(self, directory: str = "", rule: Dict = None, parent=None):
        super().__init__(parent)
        from core.auto_name import DEFAULT_VER
        from core import auto_name as _an
        rule = rule if isinstance(rule, dict) else {}
        self._rule = {
            "levels": rule.get("levels", ""),
            "filename": _an.stem_template(rule),
            "ver": dict(DEFAULT_VER, **(rule.get("ver") or {})),
        }
        self.setFrameShape(QFrame.StyledPanel)
        self._build(directory)

    def _build(self, directory: str):
        from core.compat import QCheckBox
        # ── 見出し（折りたたみ）────────────────────────────────────
        # r146（ユーザー指示）: ルールを «フレームで折りたたみ» たい。
        # 1 件が 6 行あるので、10 件も並ぶと目的のルールを探せない。
        # 見出しだけ残して畳めるようにし、見出しに «どこの規則か» を出す。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(dpx(6), dpx(6), dpx(6), dpx(6))
        outer.setSpacing(dpx(4))

        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(dpx(4))
        self._fold_btn = QToolButton()
        self._fold_btn.setObjectName("mfmNamingFold")
        self._fold_btn.setCheckable(True)
        self._fold_btn.setChecked(True)          # 既定は開いている
        self._fold_btn.setAutoRaise(True)
        self._fold_btn.setIcon(_rule_icon("open"))
        self._fold_btn.setFixedSize(dpx(24), dpx(24))
        self._fold_btn.setToolTip(tr("この規則を畳む／開く",
                                     "Collapse or expand this rule"))
        self._fold_btn.toggled.connect(self._on_fold_toggled)
        hl.addWidget(self._fold_btn, 0)
        self._title = _ElideLabel("")
        self._title.setTextInteractionFlags(Qt.NoTextInteraction)
        self._title.setCursor(Qt.PointingHandCursor)       # 見出しを押しても畳む／開く
        self._title.mousePressEvent = lambda _e: self._fold_btn.toggle()
        hl.addWidget(self._title, 1)
        # r146（ユーザー指示 2026-10-16）: ✕ の左隣に «複製»
        head_dup = QToolButton()
        head_dup.setIcon(_rule_icon("copy"))
        head_dup.setAutoRaise(True)
        head_dup.setFixedSize(dpx(24), dpx(24))
        head_dup.setToolTip(tr("この規則を複製（すぐ下に開く）",
                               "Duplicate this rule (opens below)"))
        head_dup.clicked.connect(lambda: self.duplicate_requested.emit(self))
        hl.addWidget(head_dup, 0)
        self._dup_btn = head_dup
        head_del = QToolButton()
        head_del.setIcon(_rule_icon("close"))
        head_del.setAutoRaise(True)
        head_del.setFixedSize(dpx(24), dpx(24))
        head_del.setToolTip(tr("この規則を削除", "Remove this rule"))
        head_del.clicked.connect(lambda: self.remove_requested.emit(self))
        hl.addWidget(head_del, 0)
        outer.addWidget(head, 0)
        self._head = head
        # 畳んだ時は見出しの高さだけにする（縦に伸びない）
        from core.compat import QSizePolicy
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

        self._body = QWidget()
        outer.addWidget(self._body, 1)

        from core.compat import QCheckBox
        layout = QGridLayout(self._body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(dpx(4))

        layout.addWidget(self._form_label(tr("ルート:", "Root:")), 0, 0)
        self._dir_edit = QLineEdit(directory)
        self._dir_edit.setPlaceholderText(
            "D:/Work/SampleProject")
        self._dir_edit.setToolTip(tr(
            "対象階層の起点になるフォルダ。",
            "The folder the target levels below are counted from."))
        layout.addWidget(self._dir_edit, 0, 1, 1, 3)

        browse_btn = QToolButton()
        face(browse_btn, "\u2026")
        browse_btn.clicked.connect(self._browse_dir)
        layout.addWidget(browse_btn, 0, 4)

        del_btn = QToolButton()
        face(del_btn, "\u2715")
        del_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        layout.addWidget(del_btn, 0, 5)

        layout.addWidget(self._form_label(tr("対象階層:", "Levels:")), 1, 0)
        self._levels_edit = QLineEdit(self._rule["levels"])
        self._levels_edit.setPlaceholderText("{Group}/{Set}/n{Item}")
        self._levels_edit.setToolTip(tr(
            "ルートからの階層を / 区切りで書きます。\n"
            "{名前} はその段のフォルダ名を拾う変数になり、\n"
            "n{Item} のように固定文字と混ぜられます。\n"
            "**ここと同じ深さのフォルダだけ** が対象です"
            "（ルート以下ならどこでも、ではありません）。",
            "Levels under the root, separated by /.\n"
            "{Name} captures that folder name as a variable, and can be mixed "
            "with literal text such as n{Item}.\n"
            "Only folders at exactly this depth are affected."))
        self._levels_edit.textChanged.connect(self._refresh_hint)
        layout.addWidget(self._levels_edit, 1, 1, 1, 5)

        layout.addWidget(self._form_label(tr("ファイル名:", "File name:")), 2, 0)
        self._file_edit = QLineEdit(self._rule["filename"])
        self._file_edit.setPlaceholderText(
            "{Group}_{Set}_{Item}_{ver}")
        self._file_edit.setToolTip(tr(
            "対象階層で決めた変数と {ver} を使えます。\n"
            "拡張子は書きません（保存時に選んだ形式が付きます）。",
            "Use the variables from the levels above, plus {ver}.\n"
            "Do not type an extension; the one chosen when saving is used."))
        self._file_edit.textChanged.connect(self._refresh_hint)
        layout.addWidget(self._file_edit, 2, 1, 1, 5)

        # ── 変数のタグ（r146 のプルダウンをタグの並びに。ユーザー指示 2026-12-09）──
        # 対象階層に書いた {...} と {ver} を «変数» として認め、タグとして並べる。
        # タグを押すと、入力中の欄（対象階層かファイル名。最後に触った方。既定は
        # ファイル名）のカーソル位置に入る。タグは押してもカーソルを奪わない。
        _vl = self._form_label(tr("変数:", "Variables:"))
        _vl.setAlignment(Qt.AlignRight | Qt.AlignTop)   # 折り返しても 1 行目の高さに付く
        _vl.setContentsMargins(0, dpx(3), 0, 0)
        layout.addWidget(_vl, 3, 0)
        self._var_box = QWidget()
        from ui.flow_layout import FlowLayout
        self._var_flow = FlowLayout(self._var_box, h_spacing=4, v_spacing=4)
        self._var_box.setToolTip(tr(
            "対象階層に書いた {名前} と {ver} です。\n"
            "押すと、入力中の欄のカーソル位置に入ります。",
            "The {Name} items from the levels above, plus {ver}.\n"
            "Click one to put it at the cursor of the field you are editing."))
        self._var_box.setStyleSheet(
            dcss("QToolButton#mfmVarTag{padding:2px 10px;border:1px solid %(hairline_strong)s;"
            "border-radius:11px;background:%(fill_subtle)s;color:%(on_surface)s;min-width:0px;}"
            "QToolButton#mfmVarTag:hover{background:%(fill_subtle_hover)s;"
            "border-color:%(primary)s;}"
            "QToolButton#mfmVarTag:pressed{background:%(fill_subtle_pressed)s;}" % _tv()))
        from core.compat import QSizePolicy
        _sp = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        _sp.setHeightForWidth(True)            # 折り返した行の分だけ高くなり、余りは取らない
        self._var_box.setSizePolicy(_sp)
        layout.addWidget(self._var_box, 3, 1, 1, 5)
        self._var_tags = []
        self._var_target = self._file_edit
        self._levels_edit.installEventFilter(self)
        self._file_edit.installEventFilter(self)

        v = self._rule["ver"]

        # 最新表記・接頭辞・桁数は «ラベル＋欄» を 1 組にして左から詰めて並べる。
        # ラベルは右揃えで欄のすぐ左（2026-12-09 の指摘: 列の伸びで欄が離れ、
        # どのラベルの欄か分からなかった）。
        layout.addWidget(self._form_label(tr("最新表記:", "Latest label:")), 4, 0)
        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(0, 0, 0, 0)
        ver_row.setSpacing(dpx(6))
        self._latest_edit = QLineEdit(str(v.get("latest_label", "cur")))
        self._latest_edit.setFixedWidth(dpx(70))
        ver_row.addWidget(self._latest_edit)
        ver_row.addSpacing(dpx(18))
        ver_row.addWidget(self._form_label(tr("接頭辞:", "Prefix:")))
        self._prefix_edit = QLineEdit(str(v.get("prefix", "v")))
        self._prefix_edit.setFixedWidth(dpx(50))
        ver_row.addWidget(self._prefix_edit)
        ver_row.addSpacing(dpx(18))
        ver_row.addWidget(self._form_label(tr("桁数:", "Digits:")))
        self._digits_spin = QSpinBox()
        self._digits_spin.setRange(1, 12)
        self._digits_spin.setValue(int(v.get("digits", 3)))
        self._digits_spin.setFixedWidth(dpx(64))
        ver_row.addWidget(self._digits_spin)
        ver_row.addStretch(1)
        layout.addLayout(ver_row, 4, 1, 1, 5)

        self._incr_cb = QCheckBox(
            tr("インクリメンタルセーブ",
               "Incremental save"))
        self._incr_cb.setChecked(bool(v.get("incremental", False)))
        self._incr_cb.setToolTip(tr(
            "ON にすると、保存ダイアログにインクリメンタルセーブの\n"
            "スイッチが出ます。そこで ON にして保存すると、既存の最新\n"
            "ファイルを «次の番号» へ複製してから、最新表記で保存します。",
            "When on, the save dialog shows an incremental-save switch. "
            "Saving with it on copies the existing latest file to the next "
            "number, then saves under the latest label."))
        layout.addWidget(self._incr_cb, 5, 0, 1, 6)

        self._hint = QLabel("")
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(
            dcss("color:%(on_surface_dim)s;font-size:%(label_px)spx;" % _tv()))
        layout.addWidget(self._hint, 6, 0, 1, 6)
        self._dir_edit.textChanged.connect(self._refresh_title)
        self._refresh_hint()
        self._refresh_title()

    # ── 折りたたみ ──────────────────────────────────────────────
    def _on_fold_toggled(self, on: bool):
        self._body.setVisible(bool(on))
        self._fold_btn.setIcon(_rule_icon("open" if on else "closed"))

    def set_collapsed(self, on: bool):
        """畳む／開く（畳んだ時は見出しだけ残る）。"""
        self._fold_btn.setChecked(not bool(on))

    def is_collapsed(self) -> bool:
        return not self._fold_btn.isChecked()

    def _refresh_title(self, *_a):
        """見出しに «どこの規則か» を出す（畳んでいても分かるように）。"""
        root = (self._dir_edit.text() or "").strip()
        levels = (self._levels_edit.text() or "").strip()
        if root and levels:
            txt = "%s  /  %s" % (root.rstrip("/\\"), levels)
        else:
            txt = root or levels or tr("（未設定の規則）", "(empty rule)")
        self._title.setText(txt)
        self._title.setToolTip(txt)

    # ── 変数の挿入 ──────────────────────────────────────────────
    def available_vars(self):
        """今このルールで使える変数（対象階層の {...} ＋ ver）。"""
        from core import auto_name as _an
        out, seen = [], set()
        for n in _an.level_vars(self._levels_edit.text() or ""):
            if n and n not in seen:
                seen.add(n)
                out.append(n)
        if "ver" not in seen:
            out.append("ver")
        return out

    @staticmethod
    def _form_label(text):
        """欄の左に付くラベル（右揃え。欄とセットに見えるように）。"""
        lab = QLabel(text)
        lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return lab

    def eventFilter(self, obj, ev):
        # 最後に触った欄を «入力中の欄» として覚える（タグを押した時の入れ先）
        from core.compat import QtCore
        if ev.type() == QtCore.QEvent.FocusIn and obj in (self._levels_edit, self._file_edit):
            self._var_target = obj
        return super().eventFilter(obj, ev)

    def var_tags(self):
        """今並んでいるタグの文字（テスト・確認用）。"""
        return [b.text() for b in self._var_tags]

    def _refresh_vars(self):
        names = ["{%s}" % n for n in self.available_vars()]
        if names == self.var_tags():
            return
        for b in self._var_tags:
            self._var_flow.removeWidget(b)
            b.hide()                              # 消えるまでの間に古いタグが重なって見えないように
            b.deleteLater()
        self._var_tags = []
        for text in names:
            b = QToolButton(self._var_box)
            b.setObjectName("mfmVarTag")
            b.setText(text)
            b.setFocusPolicy(Qt.NoFocus)          # 押しても欄のカーソルを奪わない
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tr("入力中の欄のカーソル位置に %s を入れます", "Put %s at the cursor") % text)
            b.clicked.connect(lambda _c=False, t=text: self._insert_var(t))
            self._var_flow.addWidget(b)
            self._var_tags.append(b)
        self._var_box.updateGeometry()

    def _insert_var(self, text=""):
        """変数を入力中の欄の **カーソルのある位置** へ入れる（選択中なら置き換える）。"""
        if not text:
            return ""
        e = self._var_target if self._var_target in (self._levels_edit, self._file_edit) else self._file_edit
        cur = e.text()
        pos = e.cursorPosition()
        if e.hasSelectedText():
            a = e.selectionStart()
            b = a + len(e.selectedText())
            cur, pos = cur[:a] + cur[b:], a
        e.setText(cur[:pos] + text + cur[pos:])
        e.setCursorPosition(pos + len(text))
        e.setFocus()
        return text

    def _refresh_hint(self, *_a):
        """書いた内容から «こうなります» をその場に出す。"""
        from core import auto_name as _an
        levels = self._levels_edit.text()
        filename = self._file_edit.text()
        names = _an.level_vars(levels)
        # r146: 同じ変数を 2 段で使う書き方（{Section}/…/SK_{Section}_{Chara}）は
        # 正しいのに «変数: Section, Category, Section, Chara, Flow» と重複表示
        # されていて、壊れているように見えていた（ユーザー報告 2026-10-11）。
        uniq, seen = [], set()
        for n in names:
            if n not in seen:
                seen.add(n)
                uniq.append(n)
        dup = [n for n in uniq if names.count(n) > 1]
        miss = _an.missing_vars({"levels": levels, "filename": filename})
        parts = []
        if uniq:
            parts.append(tr("変数: %s", "Variables: %s") % ", ".join(uniq))
        if dup:
            parts.append(tr("同じ変数を複数の段で使用: %s（同じ値になります）",
                            "Used on several levels: %s (same value)")
                         % ", ".join(dup))
        if miss:
            parts.append(tr("対象階層に無い変数: %s",
                            "Not defined in the levels: %s") % ", ".join(miss))
        self._hint.setText("\u3000/\u3000".join(parts) if parts else tr(
            "例: 対象階層 {Group}/n{Item} → ファイル名 {Group}_{Item}_{ver}（拡張子は保存時）",
            "e.g. levels {Group}/n{Item} \u2192 file name {Group}_{Item}_{ver} (extension comes from the save dialog)"))
        self._refresh_vars()
        self._refresh_title()

    def _browse_dir(self):
        from core.compat import QFileDialog
        d = pick_directory(
            self, tr("ルートを選択", "Select the root"),
            self._dir_edit.text() or "",
            QFileDialog.ShowDirsOnly | QFileDialog.DontUseNativeDialog)   # ネイティブは mayapy でクラッシュ（r64）
        if d:
            self._dir_edit.setText(d)

    def get_data(self):
        from core import auto_name as _an
        return self._dir_edit.text(), {
            "levels": self._levels_edit.text().strip(),
            # r145: 拡張子は設定に入れない（保存時に選んだ形式を付ける）
            "filename": _an.stem_template(
                {"filename": self._file_edit.text().strip()}),
            "ver": {
                "latest_label": self._latest_edit.text().strip() or "cur",
                "prefix": self._prefix_edit.text().strip() or "v",
                "digits": int(self._digits_spin.value()),
                "incremental": bool(self._incr_cb.isChecked()),
            },
        }


# ---------------------------------------------------------------------------
# Settings Dialog
# ---------------------------------------------------------------------------

class SettingsDialog(QDialog):

    settings_changed = Signal()
    # 見た目の設定は «選んだらすぐ» 反映する（OK / 適用を待たない）。
    # 窓が作り直されるので、書きかけの他の項目は carry_state で引き継ぐ。
    language_picked = Signal(str)
    theme_picked = Signal(str)
    scale_picked = Signal(int)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self._sm = settings_manager
        self.setWindowTitle(tr("設定", "Settings"))
        fit_minimum(self, 480, 360)
        fit_resize(self, 640, 540)        # 英語でもタブが折り返さない幅
        from ui.dialog_util import apply_window_buttons as _awb
        _awb(self)   # r146: ✕ を必ず押せる状態にする
        self._build_ui()
        self._load_values()

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(dpx(12), dpx(12), dpx(12), dpx(12))
        root.setSpacing(dpx(8))

        self._tabs = QTabWidget()
        root.addWidget(self._tabs)

        self._tabs.addTab(self._tab_general(),     tr("一般", "General"))
        self._tabs.addTab(self._tab_browser(),     tr("ブラウザ", "Browser"))
        self._tabs.addTab(self._tab_history(),     tr("履歴 / ブックマーク", "History / Bookmarks"))
        self._tabs.addTab(self._tab_maya(),        "Maya")
        self._tabs.addTab(self._tab_auto_naming(), tr("自動命名", "Auto Naming"))
        from ui.user_menu_tab import UserMenuTab
        self._user_menu_tab = UserMenuTab()
        self._tabs.addTab(self._user_menu_tab, tr("右クリック", "Right-click"))

        # ── Bottom buttons ────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        reset_btn = QPushButton(tr("デフォルトに戻す", "Restore Defaults"))
        reset_btn.clicked.connect(self._reset_defaults)
        btn_row.addWidget(reset_btn)

        cancel_btn = QPushButton(tr("キャンセル", "Cancel"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        ok_btn = QPushButton("OK")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self._apply_and_close)
        btn_row.addWidget(ok_btn)

        apply_btn = QPushButton(tr("適用", "Apply"))
        apply_btn.clicked.connect(self._apply)
        btn_row.addWidget(apply_btn)

        root.addLayout(btn_row)

    # ── Tab: 一般 ─────────────────────────────────────────────────────

    def _tab_general(self) -> QWidget:
        w = QWidget()
        layout = QFormLayout(w)
        layout.setSpacing(dpx(8))

        layout.addRow(_SectionLabel(tr("言語と大きさ", "Language and size")))
        self._lang_combo = SegmentedSwitch()
        for label, value in lang_items():
            self._lang_combo.addItem(label, value)
        self._lang_combo.setToolTip(tr("System: OS（Maya の中では Maya）の言語に合わせる",
                                       "System: follow the OS language (or Maya's, inside Maya)"))
        self._lang_combo.activated.connect(
            lambda _i: self.language_picked.emit(self._lang_combo.currentData()))
        self._scale_combo = QComboBox()
        for p in ui_scale.PERCENTS:
            self._scale_combo.addItem("%d%%" % p, p)
        self._scale_combo.setToolTip(tr("文字と部品の大きさ（画面の拡大率はそのまま反映されます）",
                                        "Text and control size (your display scaling is applied as is)"))
        self._scale_combo.activated.connect(
            lambda _i: self.scale_picked.emit(self._scale_combo.currentData()))
        both = QHBoxLayout()                 # 言語と大きさは隣同士に置く（全ツール共通）
        both.setSpacing(dpx(6))
        both.addWidget(self._lang_combo)
        both.addSpacing(dpx(6))
        both.addWidget(QLabel(tr("大きさ:", "Size:")))
        both.addWidget(self._scale_combo)
        both.addStretch(1)
        layout.addRow(tr("表示言語:", "UI Language:"), both)

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("テーマ", "Theme")))
        self._theme_combo = SegmentedSwitch()
        self._theme_combo.addItems([
            "System",
            tr("ライト", "Light"),
            tr("ダーク", "Dark"),
        ])
        self._theme_combo.setToolTip(tr("System: OS のテーマに合わせる", "System: follow the OS theme"))
        self._theme_combo.activated.connect(
            lambda i: self.theme_picked.emit(("system", "light", "dark")[i]))
        layout.addRow(tr("テーマ:", "Theme:"), self._theme_combo)

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("クリック動作", "Click Actions")))

        # 「プレビュー」は「開く」と同一動作のため統合済み
        self._single_click_combo = QComboBox()
        self._single_click_combo.addItems([
            tr("開く", "Open"), tr("インポート", "Import"),
            tr("リファレンス", "Reference"), tr("何もしない (None)", "None")])
        layout.addRow(tr("シングルクリック:", "Single click:"),
                      self._single_click_combo)

        self._double_click_combo = SegmentedSwitch()
        self._double_click_combo.addItems([
            tr("開く", "Open"), tr("インポート", "Import"),
            tr("リファレンス", "Reference")])
        layout.addRow(tr("ダブルクリック:", "Double click:"),
                      self._double_click_combo)

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("表示", "Display")))

        self._show_hidden_cb = QCheckBox(tr("隠しファイルを表示", "Show hidden files"))
        layout.addRow("", self._show_hidden_cb)

        return w

    # ── Tab: ブラウザ ─────────────────────────────────────────────────

    def _tab_browser(self) -> QWidget:
        w = QWidget()
        layout = QFormLayout(w)
        layout.setSpacing(dpx(8))

        layout.addRow(_SectionLabel(tr("カラムビュー", "Column view")))

        # 「最大カラム深度」は廃止（フルパス保持。ルート自動シフトは
        # スクロール整合性を壊すため r54 で完全無効化）。ウィジェットは互換のため
        # 残すが非表示。
        self._col_depth_spin = QSpinBox()
        self._col_depth_spin.setRange(1, 12)
        self._col_depth_spin.setVisible(False)

        self._col_auto_width_cb = QCheckBox(tr("カラム幅を最大文字数に合わせる",
                                               "Fit column width to the longest name"))
        layout.addRow("", self._col_auto_width_cb)

        # r120: スライドアニメーション（ユーザー指示 2026-10-02）
        self._col_slide_cb = QCheckBox(tr(
            "フォルダを開く時にカラムを滑らせる",
            "Slide the columns when opening a folder"))
        layout.addRow("", self._col_slide_cb)
        self._col_slide_cb.setToolTip(tr(
            "切ると、クリックした位置へ «一気に» 移動します。\n"
            "滑らかさは無くなりますが、スライド中の描画が丸ごと不要になるので\n"
            "カラムやファイルが多い時のカクつきが出ません。",
            "When off, the view jumps straight to the clicked column.\n"
            "You lose the smooth slide, but nothing has to be redrawn while it\n"
            "moves, so it never stutters with many columns or files."))

        # r146: D&D の «落とした時にどうするか»（ユーザー指示・持ち越し）
        self._drop_menu_cb = QCheckBox(tr(
            "ドラッグ＆ドロップで «移動 / コピー / 高度なコピー» を選ぶ",
            "Ask move / copy / advanced copy on drag-and-drop"))
        layout.addRow("", self._drop_menu_cb)
        self._drop_menu_cb.setToolTip(tr(
            "Unreal Engine と同じで、落とした場所にメニューが出ます。\n"
            "Ctrl を押しながら落とせばコピー、Shift なら移動で、メニューは出ません。\n"
            "切ると従来どおり «落としたら移動»（Ctrl でコピー）になります。",
            "A menu appears where you drop, as in Unreal Engine.\n"
            "Hold Ctrl to copy or Shift to move without the menu.\n"
            "When off, dropping moves straight away (Ctrl copies)."))

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("サムネイル", "Thumbnails")))

        self._thumb_size_spin = QSpinBox()
        self._thumb_size_spin.setRange(32, 512)
        self._thumb_size_spin.setSingleStep(32)
        self._thumb_size_spin.setSuffix(" px")
        layout.addRow(tr("サムネイルサイズ:", "Thumbnail size:"), self._thumb_size_spin)

        self._thumb_cache_spin = QSpinBox()
        self._thumb_cache_spin.setRange(16, 2048)
        self._thumb_cache_spin.setSingleStep(32)
        self._thumb_cache_spin.setSuffix(tr(" 件", " items"))
        layout.addRow(tr("キャッシュ件数:", "Cached items:"), self._thumb_cache_spin)

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("表示拡張子", "Extensions shown")))

        default_exts = [".ma", ".mb", ".fbx", ".obj", ".abc",
                        ".usd", ".usda", ".usdc", ".py", ".mel"]
        self._ext_list = ExtensionListWidget(default_exts)
        layout.addRow("", self._ext_list)

        return w

    # ── Tab: 履歴 / ブックマーク ──────────────────────────────────────

    def _tab_history(self) -> QWidget:
        w = QWidget()
        layout = QFormLayout(w)
        layout.setSpacing(dpx(8))

        layout.addRow(_SectionLabel(tr("履歴", "History")))

        self._history_max_spin = QSpinBox()
        self._history_max_spin.setRange(5, 1000)
        self._history_max_spin.setSuffix(tr(" 件", " items"))
        self._history_max_spin.setToolTip(tr(
            "履歴に残しておくフォルダの数。超えた分は古いものから消えます。",
            "How many folders to keep in the history; the oldest drop off."))
        layout.addRow(tr("保持件数:", "Keep:"), self._history_max_spin)

        self._history_per_maya_cb = QCheckBox(tr(
            "Maya の中で使う時、Maya のバージョン別に分ける（OFF = 全て共通）",
            "Inside Maya, keep a separate list per Maya version (off = shared)"))
        # r119: «ON だと何が起きるか» が分からない、という指摘。具体例で示す。
        self._history_per_maya_cb.setToolTip(tr(
            "«Maya の中から» このツールを開いた時だけ効きます。\n"
            "スタンドアロン（単体起動）では常に共通の履歴です。\n"
            "ヘッダーの «起動する Maya» を切り替えても履歴は変わりません。\n\n"
            "OFF（既定）: Maya 2026 の中でも 2025 の中でも同じ履歴。\n"
            "ON: Maya 2026 の中で開いたフォルダは 2025 の中では出ません。\n"
            "　　バージョンごとに扱う案件が完全に分かれている場合向け。",
            "Applies only when this tool runs INSIDE Maya.\n"
            "Standalone always uses the shared history, and changing the\n"
            "“Maya to launch” dropdown never switches it.\n\n"
            "Off (default): the same history inside 2026 and inside 2025.\n"
            "On: a folder opened inside 2026 does not appear inside 2025."))
        layout.addRow("", self._history_per_maya_cb)

        layout.addRow(_HLine())
        layout.addRow(_SectionLabel(tr("ブックマーク", "Bookmarks")))

        self._bm_per_maya_cb = QCheckBox(tr(
            "Maya の中で使う時、Maya のバージョン別に分ける（OFF = 全て共通）",
            "Inside Maya, keep a separate set per Maya version (off = shared)"))
        self._bm_per_maya_cb.setToolTip(tr(
            "«Maya の中から» このツールを開いた時だけ効きます。\n"
            "スタンドアロン（単体起動）では常に共通のブックマークです。\n"
            "ヘッダーの «起動する Maya» を切り替えても変わりません。\n\n"
            "ON: Maya 2026 の中で登録したものは 2025 の中では出ません。",
            "Applies only when this tool runs INSIDE Maya.\n"
            "Standalone always uses the shared bookmarks, and changing the\n"
            "“Maya to launch” dropdown never switches them.\n\n"
            "On: what you add inside 2026 does not show up inside 2025."))
        layout.addRow("", self._bm_per_maya_cb)

        return w

    # ── Tab: Maya ─────────────────────────────────────────────────────

    def _tab_maya(self) -> QWidget:
        w = QWidget()
        layout = QFormLayout(w)
        layout.setSpacing(dpx(8))

        layout.addRow(_SectionLabel(tr("起動", "Launch")))

        self._maya_args_edit = QLineEdit()
        self._maya_args_edit.setPlaceholderText(tr("-batch など（スペース区切り）",
                                                   "e.g. -batch (space separated)"))
        layout.addRow(tr("追加引数:", "Extra arguments:"), self._maya_args_edit)

        self._standby_cb = QCheckBox(tr("裏起動", "Standby"))
        self._standby_cb.setToolTip(tr(
            "使用中の Maya とは別に、起動済みの Maya を 1 つ裏で待たせます。\n"
            "用意ができていれば、すぐに開きます。\n"
            "待たせている間、Maya 1 つ分のメモリを使います。",
            "Keeps one extra Maya started in the background.\n"
            "Once it is ready, Maya opens right away.\n"
            "It uses the memory of one Maya while waiting."))
        self._standby_cb.setVisible(not getattr(self.parent(), "_inside_maya", False))
        layout.addRow("", self._standby_cb)
        self._autostart_cb = QCheckBox(tr("Windows と同時に開始", "Start with Windows"))
        self._autostart_cb.setVisible(not getattr(self.parent(), "_inside_maya", False))
        self._standby_cb.toggled.connect(self._sync_autostart)
        layout.addRow("", self._autostart_cb)

        self._last_maya_ver_edit = QLineEdit()
        self._last_maya_ver_edit.setReadOnly(True)
        self._last_maya_ver_edit.setStyleSheet(dcss("color:%(on_surface_dim)s;" % _tv()))
        layout.addRow(tr("最後に使用したバージョン:", "Last version used:"), self._last_maya_ver_edit)

        return w

    # ── Tab: 自動命名 ─────────────────────────────────────────────────

    def _tab_auto_naming(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setSpacing(dpx(6))

        # r139: **ルールの編集口はここから廃止した。**
        # 従来はここが «共通» 設定で、プリセットが自前の設定を持たない時の
        # フォールバックだったが、それは «プリセット毎設定を後から足した際の
        # 後方互換» であって、ユーザー向けの意図は無かった（指摘 2026-10-08）。
        # 二重管理をやめ、規則はプリセットエディタに一本化する。
        # r146（ユーザー指示 2026-10-16）: ここにあった «全体のキルスイッチ»
        # も廃止。プリセット側の「自動命名を有効にする」と同じ文言で、
        # ここが OFF だとプリセット側を ON にしても効かない罠になっていた
        # （実機で規則が効かなかった正体）。有効／無効はプリセット側だけ。

        layout.addWidget(_SectionLabel(tr("規則の場所", "Where the rules live")))
        info = QLabel(tr("ツール › クイックナビ プリセットエディタ › 自動命名",
                         "Tools › Quick Nav Preset Editor › Auto Naming"))
        info.setToolTip(tr(
            "指定ディレクトリ以下で新規ファイルを保存する際、\n"
            "テンプレートに従って自動的にファイル名を提案します。\n\n"
            "規則はツール →「クイックナビ プリセットエディタ...」→「自動命名」で\n"
            "設定します。どのプリセットに入れた規則でも、そのフォルダへ\n"
            "保存する限り効きます。",
            "When you save a new file under a folder a rule names, the file "
            "name is suggested from its template.\n\n"
            "Rules live in Tools > \u201cQuick Nav Preset Editor...\u201d > "
            "\u201cAuto Naming\u201d, and apply whenever you save into the "
            "folder they name - whichever preset holds them."))
        layout.addWidget(info)
        layout.addStretch(1)

        return w

    # ------------------------------------------------------------------
    # Load / Apply values
    # ------------------------------------------------------------------

    def _load_values(self):
        sm = self._sm
        from core import user_menus as _um
        self._user_menu_tab.set_items(_um.load(sm))

        # 一般
        theme_map = {"system": 0, "light": 1, "dark": 2}
        self._theme_combo.setCurrentIndex(theme_map.get(sm.get("theme", "dark"), 2))

        # 言語モード
        self._lang_combo.setCurrentIndex(
            max(0, self._lang_combo.findData(saved_mode(sm))))
        self._scale_combo.setCurrentIndex(
            max(0, self._scale_combo.findData(ui_scale.saved_percent(sm))))

        # 「プレビュー」は「開く」へ移行済み
        single_map = {"open": 0, "preview": 0, "import": 1,
                      "reference": 2, "none": 3}
        self._single_click_combo.setCurrentIndex(
            single_map.get(sm.get("single_click_action", "none"), 3))
        double_map = {"open": 0, "preview": 0, "import": 1, "reference": 2}
        self._double_click_combo.setCurrentIndex(
            double_map.get(sm.get("double_click_action", "open"), 0))

        self._show_hidden_cb.setChecked(sm.get("show_hidden_files", False))
        self._drop_menu_cb.setChecked(bool(sm.get("drop_action_menu", True)))

        # ブラウザ
        self._col_depth_spin.setValue(sm.get("column_max_depth", 4))
        self._col_auto_width_cb.setChecked(sm.get("column_auto_width", True))
        self._col_slide_cb.setChecked(sm.get("column_slide_animation", True))
        self._thumb_size_spin.setValue(sm.get("thumbnail_size", 128))
        self._thumb_cache_spin.setValue(sm.get("thumbnail_cache_size", 256))

        exts = sm.get("file_extensions_visible", [])
        if exts:
            self._ext_list.set_extensions(exts)

        # 履歴・ブックマーク
        self._history_max_spin.setValue(sm.get("history_max_count", 50))
        self._history_per_maya_cb.setChecked(sm.get("history_per_maya", False))
        self._bm_per_maya_cb.setChecked(sm.get("bookmarks_per_maya", False))

        # Maya
        args = sm.get("maya_launch_args", [])
        self._maya_args_edit.setText(" ".join(args))
        self._last_maya_ver_edit.setText(sm.get("last_maya_version", ""))
        self._standby_cb.setChecked(sm.get("maya_standby", False))
        self._autostart_cb.setChecked(sm.get(autostart.KEY, False))
        self._sync_autostart()

        # 自動命名（r139: ルールの編集はプリセットエディタへ一本化。ここは入/切）

    def _sync_autostart(self, *_a):
        """裏起動がオンの EXE でだけ選べる。選べない時は理由を説明に出す。"""
        cb = self._autostart_cb
        why = "" if autostart.can() else tr("EXE で使っている時だけ選べます", "Available only in the EXE version")
        if not why and not self._standby_cb.isChecked():
            why = tr("裏起動をオンにすると選べます", "Turn on Standby to use this")
        cb.setEnabled(not why)
        cb.setToolTip(why or tr("窓を出さずに通知領域で始め、Windows が落ち着いてから裏の Maya を用意します。",
                                "Starts in the notification area without a window,\n"
                                "then prepares standby Maya once Windows has settled."))

    def _apply(self):
        sm = self._sm

        # 一般
        theme_map = {0: "system", 1: "light", 2: "dark"}
        sm.set("theme", theme_map.get(self._theme_combo.currentIndex(), "dark"),
               save=False)

        sm.set("ui_language", self._lang_combo.currentData() or "system", save=False)

        sm.set(ui_scale.KEY, self._scale_combo.currentData() or 100, save=False)

        single_map = {0: "open", 1: "import", 2: "reference", 3: "none"}
        sm.set("single_click_action",
               single_map.get(self._single_click_combo.currentIndex(), "open"),
               save=False)
        double_map = {0: "open", 1: "import", 2: "reference"}
        sm.set("double_click_action",
               double_map.get(self._double_click_combo.currentIndex(), "open"),
               save=False)
        sm.set("show_hidden_files", self._show_hidden_cb.isChecked(), save=False)
        sm.set("drop_action_menu", self._drop_menu_cb.isChecked(), save=False)

        # ブラウザ
        sm.set("column_max_depth", self._col_depth_spin.value(), save=False)
        sm.set("column_auto_width", self._col_auto_width_cb.isChecked(), save=False)
        sm.set("column_slide_animation", self._col_slide_cb.isChecked(), save=False)
        sm.set("thumbnail_size", self._thumb_size_spin.value(), save=False)
        sm.set("thumbnail_cache_size", self._thumb_cache_spin.value(), save=False)
        sm.set("file_extensions_visible", self._ext_list.get_extensions(), save=False)

        # 履歴・ブックマーク
        sm.set("history_max_count", self._history_max_spin.value(), save=False)
        sm.set("history_per_maya", self._history_per_maya_cb.isChecked(), save=False)
        sm.set("bookmarks_per_maya", self._bm_per_maya_cb.isChecked(), save=False)

        # Maya
        args_text = self._maya_args_edit.text().strip()
        sm.set("maya_launch_args", args_text.split() if args_text else [], save=False)

        # 自動命名（r139: 全体のキルスイッチだけ。ルールは触らない）

        # 右クリック › ユーザー（2026-12-16）
        from core import user_menus as _um
        _um.save(sm, self._user_menu_tab.get_items(), write=False)

        sm.set(autostart.KEY, self._autostart_cb.isChecked(), save=False)
        sm.save()
        want = self._standby_cb.isChecked()
        ctl = getattr(self.parent(), "_standby", None)
        if ctl is not None and want != ctl.on():      # 連携の更新を断られたらオフのまま
            self._standby_cb.setChecked(ctl.set_enabled(want))
        self.settings_changed.emit()

    # ── 窓の作り直しをまたぐ «書きかけ»（ui/relaunch_carry.py）─────────────
    _CARRY = {"combo": ("_single_click_combo", "_double_click_combo"),
              "check": ("_show_hidden_cb", "_drop_menu_cb", "_col_auto_width_cb",
                        "_col_slide_cb", "_history_per_maya_cb", "_bm_per_maya_cb",
                        "_standby_cb", "_autostart_cb"),
              "spin": ("_col_depth_spin", "_thumb_size_spin", "_thumb_cache_spin",
                       "_history_max_spin"),
              "text": ("_maya_args_edit",)}
    _CARRY_IO = {"combo": ("currentIndex", "setCurrentIndex"), "check": ("isChecked", "setChecked"),
                 "spin": ("value", "setValue"), "text": ("text", "setText")}

    def carry_state(self) -> dict:
        st = {"tab": self._tabs.currentIndex(), "size": (undpx(self.width()), undpx(self.height())),
              "exts": self._ext_list.get_extensions(), "menus": self._user_menu_tab.get_items()}
        for kind, names in self._CARRY.items():
            for n in names:
                st[n] = getattr(getattr(self, n), self._CARRY_IO[kind][0])()
        return st

    def apply_carry(self, st: dict):
        for kind, names in self._CARRY.items():
            for n in names:
                getattr(getattr(self, n), self._CARRY_IO[kind][1])(st[n])
        self._ext_list.set_extensions(st["exts"])
        self._user_menu_tab.set_items(st["menus"])
        self._tabs.setCurrentIndex(st["tab"])
        fit_resize(self, *st["size"])

    def _apply_and_close(self):
        self._apply()
        self.accept()

    def _reset_defaults(self):
        ret = QMessageBox.question(
            self, tr("リセット確認", "Confirm reset"),
            tr("すべての設定をデフォルト値に戻しますか？", "Restore every setting to its default?"),
            QMessageBox.Yes | QMessageBox.No
        )
        if ret == QMessageBox.Yes:
            from core.settings_manager import DEFAULT_SETTINGS
            for key, val in DEFAULT_SETTINGS.items():
                self._sm.set(key, val, save=False)
            self._sm.save()
            self._load_values()
            self.settings_changed.emit()

    # ------------------------------------------------------------------
    # Auto-naming helpers
    # ------------------------------------------------------------------

    # r139: ルール行の追加・削除はプリセットエディタ側へ移った。
    # AutoNamingRuleRow 自体はあちらから import されているのでこのファイルに残す。
