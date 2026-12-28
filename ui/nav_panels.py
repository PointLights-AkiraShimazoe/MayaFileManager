"""
Nav Panels
===========
The central QMainWindow that hosts all panels as dockable widgets.

Layout (default)
----------------
  ┌─────────────────────────────────────────────────────┐
  │  MenuBar                                            │
  │  ToolBar (quick-nav buttons, Maya ver, action mode) │
  ├──────────────┬──────────────────────────┬───────────┤
  │  Bookmark    │                          │ History   │
  │  Panel       │  Browser Panel           │ Panel     │
  │  (dock-left) │  (central)               │(dock-right│
  │              │                          │           │
  │              │                          │           │
  ├──────────────┴──────────────────────────┴───────────┤
  │  StatusBar (path | Maya version | message)          │
  └─────────────────────────────────────────────────────┘
"""
from core.diag import swallow as _swallow  # r112
from core.compat import is_alive as _is_alive  # r146

from typing import List

from core.compat import (
    Qt, Signal, QObject, QWidget, QHBoxLayout, QLabel, QToolButton,
    QScrollArea, QFrame, QSizePolicy, QSize, QtCore,
)
from core.own_theme import qss_vars
from core.settings_manager import SettingsManager
from core.i18n import tr
from core.line_icons import face
from core.ui_scale import dcss, dpx
from ui.elide_combo import ElideCombo
def _tv():
    """テーマトークン（色・形状・書体）。**遅延 import** すること。
    トップレベルで core.theme_engine から名前を取り込むと、Maya 内の
    ホットリロードや部分再読込で «partially initialized module» に当たり
    ImportError（cannot import name 'qss_vars'）になる（r82 で実害）。"""
    return qss_vars()


# ---------------------------------------------------------------------------
# History Panel (inline – keeps it self-contained)
# ---------------------------------------------------------------------------


class HistoryPanel(QWidget):

    navigate_requested = Signal(str)

    def __init__(self, settings_manager: SettingsManager, parent=None):
        super().__init__(parent)
        self._sm = settings_manager
        from core.compat import QListWidget, QAbstractItemView, QToolButton, QVBoxLayout, QHBoxLayout, QLabel
        # 視認性の階層（r56）: サイドバーは «脇役» の面（theme_engine の #mfmSidePanel）
        self.setObjectName("mfmSidePanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(dpx(4), dpx(4), dpx(4), dpx(4))
        header.addWidget(QLabel(tr("履歴", "History")))
        header.addStretch()
        clr_btn = QToolButton()
        clr_btn.setText(tr("クリア", "Clear"))
        clr_btn.clicked.connect(self._clear_history)
        header.addWidget(clr_btn)
        layout.addLayout(header)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self._list)

        self.refresh()

    def refresh(self):
        from core.compat import QListWidgetItem
        self._list.clear()
        for path in self._sm.get_history():
            item = QListWidgetItem(path)
            item.setToolTip(path)
            self._list.addItem(item)

    def _on_double_click(self, item):
        self.navigate_requested.emit(item.text())

    def _clear_history(self):
        self._sm.clear_history()
        self._list.clear()


# ---------------------------------------------------------------------------
# Quick-nav toolbar area
# ---------------------------------------------------------------------------

class _NavRow(QWidget):
    """ナビボタンの並び。文字が入る幅より狭くはならない。

    全体の QSS が QToolButton の最小の幅を 0 にしているので、並びの側で幅を
    守らないと、横スクロールになる前にボタンが潰れて名前が切れる（2026-12-26）。"""

    def minimumSizeHint(self):
        return self.layout().sizeHint()

    def event(self, e):
        r = super().event(e)
        if e.type() == QtCore.QEvent.LayoutRequest:
            sc = self.parentWidget() and self.parentWidget().parentWidget()
            if isinstance(sc, _NavScroll):
                sc.updateGeometry()
        return r


class _NavScroll(QScrollArea):
    """入り切らない時は横に流す。スクロールバーの分だけ高くして、ボタンに重ねない。"""

    _over = False

    def _height(self):
        row = self.widget().minimumSizeHint()
        self._over = row.width() > self.width()
        return row.height() + (self.horizontalScrollBar().sizeHint().height() if self._over else 0)

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self._height())

    def minimumSizeHint(self):
        return QSize(dpx(80), self._height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.widget() and (self.widget().minimumSizeHint().width() > self.width()) != self._over:
            self.updateGeometry()

    def wheelEvent(self, e):
        d = e.angleDelta()
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0:
            bar.setValue(bar.value() - (d.y() or d.x()))
            e.accept()
        else:
            e.ignore()


class QuickNavBar(QWidget):
    """Row of quick-navigation buttons loaded from settings presets."""

    navigate_requested = Signal(str)
    # r95: プリセットが切り替わった（変更前, 変更後）。BrowserArea が
    # «プリセット毎の最後に見ていたディレクトリ» の保存/復元に使う。
    preset_changed = Signal(str, str)

    # 開いている全インスタンス（マルチエリア間でプリセット変更を一括反映する）
    _instances: list = []

    @classmethod
    def live_instances(cls):
        """C++ 側も生きているインスタンスだけを返す（死んだものは一覧から外す）。

        ユーザー報告 2026-10-31: プリセットを変えると
        «Internal C++ object (QuickNavBar) already deleted»。閉じたエリアの
        プリセット行は C++ 側が消えても Python の入れ物が残ることがあり、
        weakref だけでは «死んでいる» と分からない。リンク ON の時に
        その入れ物へ切替を伝えて落ちていた（2026-10-08 にも同じ経路で
        QHBoxLayout 版が出ていた。その時は refresh の中だけを守っていた）。"""
        alive, out = [], []
        for ref in cls._instances:
            w = ref()
            if w is None or not _is_alive(w):
                continue
            alive.append(ref)
            out.append(w)
        cls._instances = alive
        return out

    @classmethod
    def refresh_all(cls):
        """全エリアのプリセット行を再構築する（編集保存・プリセット切替時）。"""
        for w in cls.live_instances():
            try:
                w.refresh()
            except RuntimeError:
                pass   # C++側が破棄済み

    def __init__(self, settings_manager: SettingsManager, parent=None):
        super().__init__(parent)
        import weakref
        QuickNavBar._instances.append(weakref.ref(self))
        self._sm = settings_manager
        self._buttons: List[QToolButton] = []
        # プリセット選択は «エリア毎» に独立（リンクON時のみ全エリア連動）。
        # 初期値は最後に使ったプリセット（グローバル設定）。
        self._active = self._sm.get("quick_nav_preset", "default")
        # 視認性の階層（r56）: プリセット行は «脇役» の面（#mfmPresetBar）
        self.setObjectName("mfmPresetBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        # 左余白は BrowserArea の body 側で一括確保する（プリセット行と
        # 下のパネル群の左端が揃うように、ここでは最小限にする）
        layout.setContentsMargins(dpx(4), dpx(3), dpx(4), dpx(3))
        layout.setSpacing(dpx(4))

        # プリセット選択＋編集アイコンを最左に配置
        from core.i18n import tr as _tr
        layout.addWidget(QLabel(_tr("プリセット:", "Preset:")))
        self._preset_combo = ElideCombo()
        # r144: 上限つきの可変幅（狭い時は詰まる）
        self._preset_combo.setMinimumWidth(dpx(84))
        self._preset_combo.setMaximumWidth(dpx(120))
        self._preset_combo.currentTextChanged.connect(self._on_preset_changed)
        layout.addWidget(self._preset_combo)

        # エリア間リンク（ON=明るい: プリセット変更を全エリアへ適用）
        self._link_btn = QToolButton()
        face(self._link_btn, "🔗")
        self._link_btn.setCheckable(True)
        self._link_btn.setChecked(
            bool(self._sm.get("quick_nav_link_areas", False)))
        self._link_btn.setToolTip(_tr(
            "エリア間リンク: ONの場合、プリセットの変更を全エリアに適用",
            "Link areas: when ON, preset changes apply to all areas"))
        self._link_btn.setObjectName("mfmPresetLink")
        # ON/OFF は「明るい/暗い」だけでは判別しづらいとの指摘により、
        # ON = Violet塗り＋白文字＋"🔗 ON" / OFF = 暗い文字＋"🔗 OFF" で明示
        self._link_btn.setStyleSheet(
            dcss("#mfmPresetLink{color:%(on_surface_dim)s;"
            "background:transparent;border:1px solid %(hairline)s;"
            "border-radius:%(r_pill)spx;padding:2px 12px;font-weight:%(w_strong)s;}"
            "#mfmPresetLink:checked{color:%(on_primary)s;background:%(primary)s;"
            "border-color:%(primary)s;}" % _tv()))
        self._link_btn.toggled.connect(self._on_link_toggled)
        self._update_link_look()
        layout.addWidget(self._link_btn)

        edit_btn = QToolButton()
        face(edit_btn, "✏")
        edit_btn.setToolTip(tr("クイックナビを編集", "Edit Quick Nav"))
        edit_btn.clicked.connect(self._edit_presets)
        layout.addWidget(edit_btn)

        # その横にナビボタンを並べる
        self._container = _NavRow()
        self._btn_layout = QHBoxLayout(self._container)
        self._btn_layout.setContentsMargins(0, 0, 0, 0)
        self._btn_layout.setSpacing(dpx(4))
        # r144: ナビボタンを «そのまま» 並べると、ボタンの合計幅がそのまま
        # ウィンドウ幅の下限になる（ユーザー指摘 2026-10-08: 細くできない）。
        # 横スクロールに入れて、狭い時は溢れた分をスクロールで出す。
        self._btn_scroll = _NavScroll()
        self._btn_scroll.setObjectName("mfmPresetScroll")
        self._btn_scroll.setWidget(self._container)
        self._btn_scroll.setWidgetResizable(True)
        self._btn_scroll.setFrameShape(QFrame.NoFrame)
        self._btn_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._btn_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._btn_scroll.setMinimumWidth(dpx(80))
        self._btn_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._btn_scroll.setStyleSheet(
            dcss("#mfmPresetScroll{background:transparent;border:none;}"
            "#mfmPresetScroll > QWidget > QWidget{background:transparent;}"))
        layout.addWidget(self._btn_scroll, 1)

        self.refresh()

    def refresh(self):
        # r145: 窓を閉じる途中など、C++ 側が先に消えていることがある。
        # 触る前に «生きているか» を確かめて、死んでいたら黙って帰る。
        try:
            self._btn_layout.count()
        except RuntimeError:
            return
        # Clear existing buttons
        while self._btn_layout.count():
            item = self._btn_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                # r145: «親から外してから» 捨てる。deleteLater だけだと、
                # 捨てた後にスクロールエリアの再レイアウトが走った時に
                # 死にかけのウィジェットを触りうる（実機で
                # 「Internal C++ object (QHBoxLayout) already deleted」が
                # 出ていたのと同じ経路。捕まらないと ACCESS_VIOLATION）。
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._buttons.clear()

        # Populate preset combo（選択はこのエリア固有の self._active を使う）
        presets = self._sm.get_quick_nav_presets()
        if self._active not in presets:
            # 編集で削除された場合等のフォールバック
            self._active = "default" if "default" in presets else \
                (sorted(presets.keys())[0] if presets else "default")

        self._preset_combo.blockSignals(True)
        self._preset_combo.clear()
        for name in sorted(presets.keys()):
            self._preset_combo.addItem(name)
        idx = self._preset_combo.findText(self._active)
        self._preset_combo.setCurrentIndex(max(0, idx))
        self._preset_combo.blockSignals(False)

        # Build buttons for this area's active preset
        for nav in presets.get(self._active, []):
            btn = QToolButton()
            btn.setText(nav.get("label", "?"))
            btn.setToolTip(nav.get("path", ""))
            # r151: プリセットで選んだ色（無ければテーマのまま）
            from core.preset_colors import button_qss
            _qss = button_qss(nav.get("color", ""))
            if _qss:
                btn.setObjectName("mfmNavBtnColored")
                btn.setStyleSheet(dcss(_qss))
            path = nav.get("path", "")
            btn.clicked.connect(lambda checked=False, p=path: self.navigate_requested.emit(p))
            self._btn_layout.addWidget(btn)
            self._buttons.append(btn)
        self._btn_layout.addStretch(1)      # r144: ボタンは左詰めのまま

    def active_preset(self) -> str:
        return self._active

    def set_active_preset(self, name: str, notify: bool = True):
        """このエリアの選択プリセットを切り替えて再描画する。

        notify=False は «状態復元中» に使う（復元した path を
        プリセット切替の復元で上書きさせないため）。"""
        if not _is_alive(self):
            return
        prev = self._active
        self._active = name
        self.refresh()
        if notify and prev != name:
            self.preset_changed.emit(prev, name)

    def _on_preset_changed(self, name: str):
        prev = self._active
        self._active = name
        self._sm.set("quick_nav_preset", name)   # 新規エリアの初期値として記憶
        # リンクONの時だけ他エリアへ伝播（OFFならこのエリアのみ）
        if self._sm.get("quick_nav_link_areas", False):
            for inst in QuickNavBar.live_instances():
                if inst is self:
                    continue
                try:
                    inst.set_active_preset(name)
                except RuntimeError as _e:
                    _swallow(_e, "ui/nav_panels.py _on_preset_changed(link)")
        self.refresh()
        if prev != name:
            self.preset_changed.emit(prev, name)

    def _update_link_look(self):
        """🔗ボタンの表記（ON/OFF）を状態に合わせる。"""
        on = self._link_btn.isChecked()
        face(self._link_btn, "🔗 ON" if on else "🔗 OFF")

    def _on_link_toggled(self, on: bool):
        self._sm.set("quick_nav_link_areas", bool(on))
        self._update_link_look()
        # リンク状態はグローバルなので、他エリアのボタン表示も同期する
        for inst in QuickNavBar.live_instances():
            if inst is self:
                continue
            try:
                inst._link_btn.blockSignals(True)
                inst._link_btn.setChecked(bool(on))
                inst._link_btn.blockSignals(False)
                inst._update_link_look()
            except RuntimeError as _e:
                _swallow(_e, "ui/nav_panels.py _on_link_toggled")

    def _edit_presets(self):
        from ui.quick_nav_editor import QuickNavPresetEditor
        # 親は «トップレベルウィンドウ» にする（r63）。self（プリセット行）を親に
        # すると、行の QSS（QToolButton の pill: padding 1px 12px / radius 12）が
        # ダイアログへカスケードし、24px 固定の ▲▼ の内容領域が潰れて字が消える
        # （実機で「上下ボタンが出ない」原因。グローバル QSS の padding 修正
        #   だけでは直らなかった理由）。
        # r119: 非モーダル。返り値は使わず presets_saved で受けている。
        from ui.dialog_util import show_tool_window

        def _make():
            d = QuickNavPresetEditor(self._sm, parent=self.window())
            # 編集結果は «開いている全エリア» に反映する
            d.presets_saved.connect(QuickNavBar.refresh_all)
            return d
        show_tool_window(self, "_mfm_qn_editor", _make)


# ---------------------------------------------------------------------------
# Maya連携の非同期通知（ソケット待ちをUIスレッドから隔離するため）
# ---------------------------------------------------------------------------

class _BridgeNotifier(QObject):
    """ワーカースレッドの送信結果をUIスレッドへqueued接続で運ぶ。"""
    done = Signal(bool, str, object)   # (ok, label, reply)
    conn_list = Signal(list, str)      # ([(port, label, ok, pid, dcc), ...], dcc) 接続候補スキャン結果
    dcc_idle = Signal(int, bool)       # (port, idle) r120: «前の操作が終わったか» の見張り
    # r146（2026-11-16）: 送信の結果が «どの送り先（ポート）のものか»。«実行中» の印を
    # 送り先ごとに落とすために要る（done は送り先を運ばない）。
    done_at = Signal(int, bool, bool)  # (port, ok, has_reply)
    installs = Signal(object, object, str)   # (maya, blender, reason) r146: PC のインストール状況の再走査
    app_dir = Signal(str)              # Maya が答えた設定フォルダ（裏の走査 → 画面側で照合）


# ---------------------------------------------------------------------------
# Main Window
# ---------------------------------------------------------------------------

