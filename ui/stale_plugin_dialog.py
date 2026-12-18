# -*- coding: utf-8 -*-
"""«この PC に無いプラグイン» の一覧と、記述を消すかの確認（r158）。

ユーザー指示 2026-12-02:
  全選択・全解除・選択トグルのボタンと実行ボタン。
  «実行»        選んだプラグインの読み込みの記述を削除（何も選ばれていなければ
                «削除せず開く» と同じ）
  «削除せず開く» 何を選んでいても、シーンに何もせずに開く
  «キャンセル»   開くのをやめる
  参照先にも書かれている時は、どのファイル由来かをフルパスで出す。参照先の修正も
  行うかを問う。
  （追加の指示）各プラグインを «削除／残す» としてプリセットに登録できる。登録済みは
  その通りに ON/OFF を付けて出し、未登録は «未判別» と明示して既定は OFF。
"""
import os

from core.i18n import tr
from ui.dialog_util import apply_window_buttons
from core.compat import (
    Qt, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
    QWidget, QToolButton, QFrame, QFontMetrics, QObject, Signal,
)
from core.compat import QtWidgets as _QtW

RUN, SKIP, CANCEL = "run", "skip", "cancel"


def verb_texts(kind):
    return {
        "open": (tr("開く", "Open"), tr("削除せず開く", "Open without removing")),
        "import": (tr("インポート", "Import"), tr("削除せずインポート", "Import without removing")),
        "reference": (tr("リファレンス", "Reference"),
                      tr("削除せずリファレンス", "Reference without removing")),
    }.get(kind, (tr("開く", "Open"), tr("削除せず開く", "Open without removing")))


def _sel_icon(kind, size=18):
    """選択ボタンの絵（全選択＝チェック入りの箱／全解除＝空の箱／トグル＝半分の箱）。"""
    from core.compat import QColor, QIcon
    from core.theme_engine import qss_vars
    v = qss_vars()
    icon = QIcon()
    for mode, role in ((QIcon.Normal, "on_surface"), (QIcon.Disabled, "on_surface_dim")):
        icon.addPixmap(_sel_pixmap(kind, size, QColor(v[role])), mode)
    return icon


def _sel_pixmap(kind, size, col):
    from core.compat import QPixmap, QPainter, QPen, QColor, QBrush
    pm = QPixmap(size, size)
    pm.fill(QColor(0, 0, 0, 0))
    pt = QPainter(pm)
    try:
        pt.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(col)
        pen.setWidthF(1.6)
        pt.setPen(pen)
        m = 3
        r = size - 2 * m
        pt.drawRoundedRect(m, m, r, r, 3, 3)
        if kind == "all":
            pen.setWidthF(2.0)
            pt.setPen(pen)
            pt.drawLine(int(m + r * 0.22), int(m + r * 0.55), int(m + r * 0.42), int(m + r * 0.75))
            pt.drawLine(int(m + r * 0.42), int(m + r * 0.75), int(m + r * 0.80), int(m + r * 0.28))
        elif kind == "toggle":
            pt.setBrush(QBrush(col))
            from core.compat import QtCore as _QC, QtGui as _QG
            pt.drawPolygon(_QG.QPolygonF([_QC.QPointF(x, y)
                                          for x, y in ((m, m + r), (m + r, m), (m + r, m + r))]))
    finally:
        pt.end()
    return pm


def _qss():
    """この窓の見た目（テーマの色だけを使う）。カード・見出しの帯・交互の行。"""
    try:
        from core.theme_engine import qss_vars
        v = qss_vars()
    except Exception:
        return ""
    return (
        "QFrame#mfmStaleCard{border:1px solid %(hairline)s;border-radius:%(r_s)spx;"
        "background:%(surface_container_low)s;}"
        "QFrame#mfmStaleCardHead{background:%(surface_container_high)s;border:none;"
        "border-bottom:1px solid %(hairline)s;"
        "border-top-left-radius:%(r_s)spx;border-top-right-radius:%(r_s)spx;}"
        "QFrame#mfmStaleColHead{background:%(column_header)s;border:none;border-bottom:1px solid %(hairline)s;}"
        "QFrame#mfmStaleRow{background:transparent;border:none;}"
        "QFrame#mfmStaleCat{background:transparent;border:none;}"
        "QFrame#mfmStaleRow[alt=\"true\"]{background:%(fill_subtle)s;}"
        "QFrame#mfmStaleRow:hover{background:%(state_hover)s;}"
        "QLabel,QCheckBox,QToolButton{background:transparent;}"
        "QWidget#mfmStaleBody,QWidget#mfmStaleSel,QWidget#mfmStaleInner{background:transparent;}"
        "QScrollArea{background:transparent;border:none;}"
        "QLabel#mfmStaleDim{color:%(on_surface_dim)s;}"
        "QLabel#mfmStaleHead{color:%(on_surface_dim)s;font-size:%(label_px)spx;}"
        "QLabel#mfmStaleCount{color:%(on_surface_variant)s;}"
        "QLabel#mfmStaleNew{color:%(warning)s;}"
        "QLabel#mfmStaleChanged{color:%(primary)s;font-weight:bold;}"
    ) % v


def _lab(text, width=None, role=None, bold=False, tip=None):
    lab = QLabel(text)
    if role:
        lab.setObjectName(role)
    if bold:
        f = lab.font()
        f.setBold(True)
        lab.setFont(f)
    if width:
        lab.setFixedWidth(width)
    if tip:
        lab.setToolTip(tip)
    return lab


def _strip(name, margins=(8, 3, 8, 3)):
    fr = QFrame()
    fr.setObjectName(name)
    hl = QHBoxLayout(fr)
    hl.setContentsMargins(*margins)
    hl.setSpacing(10)
    return fr, hl


def _adv(fm, text):
    f = getattr(fm, "horizontalAdvance", None)
    return f(text) if f else fm.width(text)


class _ClickRow(QFrame):
    """押すと cb を切り替える行（スイッチ以外の所を押しても切り替わる）。"""

    def __init__(self, cb):
        super().__init__()
        self._cb = cb

    def mousePressEvent(self, ev):
        if self.isEnabled():
            self._cb.toggle()
        super().mousePressEvent(ev)


class _ClickHead(QFrame):
    """押すとカードを開閉する見出しの帯。"""

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def mousePressEvent(self, ev):
        if self.isEnabled() and self._fn:
            self._fn()
        super().mousePressEvent(ev)


class StalePluginDialog(QDialog):
    """開くファイルと参照先を、ファイルごとのカード（開閉できる）で並べる。

    ユーザー指示 2026-12-02:
      * ファイルの表（ファイル・namespace・フルパス）とプラグインの表（削除・プラグイン・登録）に
        それぞれ見出し。仕切りと配置で見分けが付くように
      * 参照先はファイルごとに閉じられる
      * 選択のボタンはスイッチの列の直上（プラグインの表の見出しの帯の中）
      * 参照先は別の枠。直上の «参照先も修正» が OFF の間は操作不能
      * 全選択などで窓が広がらないこと"""

    INDENT = 30
    ROW_H = 26

    def __init__(self, info, kind="open", parent=None, rules=None, preset=""):
        super().__init__(parent)
        self.info = info
        self.rules = {k.lower(): v for k, v in (rules or {}).items()}
        self.preset = preset
        self.choice = CANCEL
        self.setWindowTitle(tr("Maya File Manager — シーンクリーンアップ",
                               "Maya File Manager — Scene cleanup"))
        self.setObjectName("mfmStalePlugins")
        apply_window_buttons(self)
        self.setStyleSheet(_qss())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        path = info["path"]
        top = list(info.get("top") or [])
        refs = dict(info.get("refs") or {})
        ns = dict(info.get("ref_ns") or {})
        per_ref = {}
        for n, ps in refs.items():
            for p in ps:
                per_ref.setdefault(p, [])
                if n not in per_ref[p]:
                    per_ref[p].append(n)
        # プラグイン以外の項目（scene_cleanup.check の extras）。ファイルごと
        self.extras = {p: dict(v) for p, v in (info.get("extras") or {}).items()}
        self.usd_available = bool(info.get("usd_available", True))
        self.top_unit = info.get("unit", "")
        self.ref_files = list(per_ref.keys())
        for p in self.extras:
            if os.path.normcase(p) != os.path.normcase(path) and p not in self.ref_files:
                self.ref_files.append(p)
                per_ref.setdefault(p, [])
        self._extra_ctls = {}                # ファイル → {項目: 部品}
        self.has_refs = bool(self.ref_files)
        self.rows = []                       # [(名前, QCheckBox, ファイル)]
        self._groups = {}                    # ファイル → [QCheckBox]
        self._bodies = {}                    # ファイル → (本体, 開閉ボタン)
        self._counts = {}                    # ファイル → 件数のラベル
        self._editables = {}                 # ファイル → 内容を変える部品（選択ボタン・行）
        self._measure(path, top, per_ref, ns)

        # ── 開くファイル ──
        lay.addWidget(self._file_colhead(with_ns=False))
        mine_card = self._card(path, os.path.basename(path), None, top, collapsible=False)
        mine_area = _QtW.QScrollArea()
        mine_area.setWidgetResizable(True)
        mine_area.setFrameShape(QFrame.NoFrame)
        holder = QWidget()
        holder.setObjectName("mfmStaleInner")
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.addWidget(mine_card)
        hv.addStretch(1)
        mine_area.setWidget(holder)
        mine_area.setMinimumHeight(min(holder.sizeHint().height() + 4, 380))
        lay.addWidget(mine_area, 1 if not self.has_refs else 2)

        # ── 参照先（別の枠。直上に «参照先も修正»）──
        self.refs_cb = QCheckBox(tr("参照先も修正", "Also fix references"))
        self.refs_cb.setToolTip(tr("ON の間だけ、下の参照先の一覧を操作でき、ON の記述を参照先のファイルからも消します",
                                   "Only while on, the reference list below is active and its ON entries are removed"))
        self.refs_frame = QFrame()
        self.refs_frame.setObjectName("mfmStaleRefs")
        if self.has_refs:
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            line.setFrameShadow(QFrame.Sunken)
            lay.addSpacing(4)
            lay.addWidget(line)
            row = QHBoxLayout()
            row.addWidget(self.refs_cb)
            row.addStretch(1)
            for exp, icon, tip in ((True, Qt.DownArrow, tr("すべて開く", "Expand all")),
                                   (False, Qt.RightArrow, tr("すべて閉じる", "Collapse all"))):
                b = QToolButton()
                b.setArrowType(icon)
                b.setAutoRaise(True)
                b.setToolTip(tip)
                b.clicked.connect(lambda _c=False, e=exp: self.set_all_expanded(e))
                row.addWidget(b)
            self._expand_btns = row
            lay.addLayout(row)
            rl = QVBoxLayout(self.refs_frame)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(0)
            rl.addWidget(self._file_colhead(with_ns=True))
            inner = QWidget()
            inner.setObjectName("mfmStaleInner")
            il = QVBoxLayout(inner)
            il.setContentsMargins(0, 6, 0, 0)
            il.setSpacing(8)
            for p in self.ref_files:
                il.addWidget(self._card(p, os.path.basename(p),
                                        ", ".join(ns.get(p) or []) or "-", per_ref[p], collapsible=True))
            il.addStretch(1)
            area = _QtW.QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(inner)
            area.setMinimumHeight(200)
            rl.addWidget(area)
            lay.addWidget(self.refs_frame, 3)
            # OFF の間は内容（スイッチ・選択ボタン）だけ変えられない。開閉と見ることはできる
            # （ユーザー指示 2026-12-04: «内容変更ができないだけで見ることは可能に»）
            self.refs_cb.toggled.connect(self._sync_refs_editable)
            self._sync_refs_editable(False)            # 既定は OFF
        else:
            self.refs_cb.setVisible(False)
            self.refs_frame.setVisible(False)

        if not info.get("complete", True):
            more = _lab(tr("参照先の一部は未確認", "Some references not checked"), role="mfmStaleDim",
                        tip=tr("時間の上限で、参照先の一部は調べていません。",
                               "Some references were skipped to stay fast."))
            lay.addWidget(more)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.run_btn = QPushButton(tr("実行", "Run"))
        self.run_btn.setDefault(True)
        self.run_btn.setToolTip(tr("ON にした記述を、参照先 → 開くファイルの順に消してから%sします",
                                   "Remove the entries switched ON (references first), then %s")
                                % verb_texts(kind)[0])
        self.run_btn.clicked.connect(self._run)
        self.skip_btn = QPushButton(verb_texts(kind)[1])
        self.skip_btn.clicked.connect(self._skip)
        cancel = QPushButton(tr("キャンセル", "Cancel"))
        cancel.clicked.connect(self.reject)
        for b in (self.run_btn, self.skip_btn, cancel):
            btns.addWidget(b)
        lay.addLayout(btns)
        self.setMinimumWidth(680)
        self.resize(860, 780 if self.has_refs else 460)

    # ── 列の幅（ファイルが変わっても列が揃うよう、全体で決める）──
    def _measure(self, path, top, per_ref, ns):
        fm = self.fontMetrics()
        bf = self.font()
        bf.setBold(True)
        bfm = QFontMetrics(bf)
        files = [path] + self.ref_files
        self._w_arrow = 22
        self._w_file = min(320, max([_adv(bfm, os.path.basename(f)) for f in files]
                                    + [_adv(fm, tr("ファイル", "File"))]) + 16)
        nss = [", ".join(ns.get(p) or []) or "-" for p in self.ref_files]
        self._w_ns = min(220, max([_adv(fm, t) for t in nss] + [_adv(fm, "namespace")]) + 16)
        self._w_count = _adv(fm, tr("削除 99 / 99", "Remove 99 / 99")) + 8
        names = list(top) + [n for v in per_ref.values() for n in v]
        self._w_sw = max(_adv(fm, tr("削除", "Remove")) + 8, 30)     # スイッチだけの幅
        self._w_plug = min(320, max([_adv(fm, n) for n in names] + [_adv(fm, tr("プラグイン", "Plug-in"))]) + 20)
        self._w_stat = max(_adv(fm, t) for t in (tr("登録", "Saved"), tr("未判別", "Undecided"),
                                                 tr("削除", "Remove"), tr("残す", "Keep"),
                                                 tr("A: ノードを消す", "A: Delete node"),
                                                 tr("B: mayaUsd を読み込む", "B: Load mayaUsd"))) + 16
        self._w_ctl = max(_adv(fm, tr("B: mayaUsd を読み込む", "B: Load mayaUsd")) + 40, 120)
        self._w_item = min(380, _adv(fm, tr("dx11Shader の参照編集（techniqueEnum）  999 件",
                                            "dx11Shader reference edits (techniqueEnum)  999")) + 24)

    def _file_colhead(self, with_ns):
        fr, hl = _strip("mfmStaleColHead")
        hl.addSpacing(self._w_arrow)
        hl.addWidget(_lab(tr("ファイル", "File"), self._w_file, "mfmStaleHead"))
        if with_ns:
            hl.addWidget(_lab("namespace", self._w_ns, "mfmStaleHead"))
        full = _lab(tr("フルパス", "Full path"), role="mfmStaleHead")
        full.setSizePolicy(_QtW.QSizePolicy.Ignored, _QtW.QSizePolicy.Preferred)
        hl.addWidget(full, 1)
        hl.addWidget(_lab(tr("件数", "Count"), self._w_count, "mfmStaleHead"))
        return fr

    def _card(self, fpath, fname, nspace, names, collapsible):
        card = QFrame()
        card.setObjectName("mfmStaleCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        head = _ClickHead(None)
        head.setObjectName("mfmStaleCardHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(8, 4, 8, 4)
        hl.setSpacing(10)
        arrow = None
        if collapsible:
            arrow = QToolButton()
            arrow.setArrowType(Qt.DownArrow)
            arrow.setAutoRaise(True)
            arrow.setFixedWidth(self._w_arrow)
            arrow.setToolTip(tr("開く／閉じる", "Expand / collapse"))
            hl.addWidget(arrow)
        else:
            hl.addSpacing(self._w_arrow)
        hl.addWidget(_lab(fname, self._w_file, bold=True, tip=fname))
        if nspace is not None:
            hl.addWidget(_lab(nspace, self._w_ns, tip=nspace))
        full = _lab(fpath, role="mfmStaleDim", tip=fpath)
        full.setTextInteractionFlags(Qt.TextSelectableByMouse)
        full.setSizePolicy(_QtW.QSizePolicy.Ignored, _QtW.QSizePolicy.Preferred)
        full.setMinimumWidth(40)
        hl.addWidget(full, 1)
        count = _lab("", self._w_count, "mfmStaleCount",
                     tip=tr("このファイルで消す記述の数 / 見つからないプラグインの数",
                            "Entries to remove / missing plug-ins in this file"))
        hl.addWidget(count)
        self._counts[fpath] = count
        cl.addWidget(head)

        body = QWidget()
        body.setObjectName("mfmStaleBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        self._groups.setdefault(fpath, [])
        self._editables.setdefault(fpath, [])
        if names:
            bl.addWidget(self._cat_label(tr("プラグイン（削除／残す）", "Plug-ins (remove/keep)")))
            bl.addWidget(self._plugin_table(fpath, names))
        ex = self._extra_for(fpath)
        if ex:
            bl.addWidget(self._cat_label(tr("その他の整理", "Other cleanup")))
            bl.addWidget(self._extra_table(fpath, ex))
        cl.addWidget(body)
        if collapsible:
            def _flip():
                self.set_expanded(fpath, not body.isVisible())
            arrow.clicked.connect(_flip)
            head._fn = _flip
        self._bodies[fpath] = (body, arrow)
        self._update_count(fpath)
        return card

    def _plugin_table(self, fpath, names):
        body = QWidget()
        body.setObjectName("mfmStaleBody")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 0, 4)
        v.setSpacing(0)
        # 選択ボタンは見出しの帯の一行上、スイッチの列の真上から（ユーザー指示 2026-12-04:
        # «削除の列がスイッチだけなのに、ヘッダーのせいで無駄に広い»）
        sw = QWidget()
        sw.setObjectName("mfmStaleSel")
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(self.INDENT - 4, 2, 8, 0)
        sl.setSpacing(0)
        for kind_, tip in (("all", tr("全選択", "Select all")),
                           ("none", tr("全解除", "Clear all")),
                           ("toggle", tr("選択トグル", "Invert selection"))):
            b = QToolButton()
            b.setIcon(_sel_icon(kind_, 16))
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.clicked.connect(lambda _c=False, k=kind_, fp=fpath: self._apply_sel(k, fp))
            sl.addWidget(b)
        sl.addStretch(1)
        v.addWidget(sw)
        colh, hl = _strip("mfmStaleColHead", (self.INDENT, 2, 8, 2))
        hl.addWidget(_lab(tr("削除", "Remove"), self._w_sw, "mfmStaleHead"))
        hl.addWidget(_lab(tr("プラグイン", "Plug-in"), self._w_plug, "mfmStaleHead"))
        hl.addWidget(_lab(tr("登録", "Saved"), self._w_stat, "mfmStaleHead",
                          tip=tr("プリセットに登録した扱い（未判別＝まだ登録していない）",
                                 "Saved choice for the preset (undecided = not saved yet)")))
        hl.addStretch(1)
        v.addWidget(colh)
        self._groups[fpath] = []
        self._editables.setdefault(fpath, []).append(sw)
        for i, n in enumerate(names):
            rule = self.rules.get(n.lower())
            cb = QCheckBox()
            cb.setChecked(bool(rule and rule.get("remove")))      # 未登録は OFF
            row = _ClickRow(cb)
            row.setObjectName("mfmStaleRow")
            row.setProperty("alt", i % 2 == 1)
            row.setFixedHeight(self.ROW_H)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(self.INDENT, 0, 8, 0)
            rl.setSpacing(10)
            cb.setFixedWidth(self._w_sw)
            rl.addWidget(cb)
            rl.addWidget(_lab(n, self._w_plug))
            if rule is None:
                st = _lab(tr("未判別", "Undecided"), self._w_stat, "mfmStaleNew")
            else:
                st = _lab(tr("削除", "Remove") if rule.get("remove") else tr("残す", "Keep"),
                          self._w_stat)
            rl.addWidget(st)
            rl.addStretch(1)
            v.addWidget(row)
            self._editables[fpath].append(row)
            cb.toggled.connect(lambda _on, fp=fpath: self._update_count(fp))
            self.rows.append((n, cb, fpath))
            self._groups[fpath].append(cb)
        return body

    def _update_count(self, fpath):
        lab = self._counts.get(fpath)
        cbs = self._groups.get(fpath, [])
        on = sum(1 for cb in cbs if cb.isChecked())
        tot = len(cbs)
        for item, w in self._extra_ctls.get(fpath, {}).items():
            tot += 1
            on += 1 if self._extra_value(w) not in (None, "keep") else 0
        if lab is not None:
            lab.setText(tr("対応 %d / %d", "Fix %d / %d") % (on, tot))

    # ── その他の整理（USD・dx11Shader の参照編集・lockNode・フレームレート）──
    def _extra_for(self, fpath):
        """このファイルの «その他» の項目 [(項目, 件数・文)]。"""
        e = self.extras.get(fpath)
        if not e:
            for p, v in self.extras.items():
                if os.path.normcase(p) == os.path.normcase(fpath):
                    e = v
                    break
        if not e:
            return []
        out = []
        if e.get("usd"):
            out.append(("usd", ""))
        if e.get("techenum"):
            out.append(("techenum", tr("%d 件", "%d") % e["techenum"]))
        if e.get("locknode"):
            out.append(("locknode", tr("%d 件", "%d") % e["locknode"]))
        if e.get("fps_diff"):
            from core.scene_cleanup import fps_text
            out.append(("fps", tr("%s（開くファイルは %s）", "%s (scene: %s)")
                        % (fps_text(e.get("unit")), fps_text(self.top_unit))))
        return out

    def _cat_label(self, text):
        fr, hl = _strip("mfmStaleCat", (12, 6, 8, 2))
        lab = _lab(text, bold=True)
        hl.addWidget(lab)
        hl.addStretch(1)
        return fr

    def _extra_table(self, fpath, items):
        from core import cleanup_rules as cr
        cl_rules = cr.cleanup_rules(self.rules) if self.rules else {}
        body = QWidget()
        body.setObjectName("mfmStaleBody")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 0, 4)
        v.setSpacing(0)
        colh, hl = _strip("mfmStaleColHead", (self.INDENT, 2, 8, 2))
        hl.addWidget(_lab(tr("対応", "Action"), self._w_ctl, "mfmStaleHead"))
        hl.addWidget(_lab(tr("項目", "Item"), self._w_item, "mfmStaleHead"))
        hl.addWidget(_lab(tr("登録", "Saved"), self._w_stat, "mfmStaleHead"))
        hl.addStretch(1)
        v.addWidget(colh)
        ctls = self._extra_ctls.setdefault(fpath, {})
        for i, (item, note) in enumerate(items):
            row = QFrame()
            row.setObjectName("mfmStaleRow")
            row.setProperty("alt", i % 2 == 1)
            row.setFixedHeight(self.ROW_H + 4)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(self.INDENT, 0, 8, 0)
            rl.setSpacing(10)
            saved = cl_rules.get(item)
            if item == "fps":
                ctl = _lab(tr("情報", "Info"), self._w_ctl, "mfmStaleDim")
            elif item == "usd":
                ctl = _QtW.QComboBox()
                for val, text in cr.choices("usd", self.usd_available):
                    ctl.addItem(text, val)
                j = ctl.findData(saved if saved else "keep")
                ctl.setCurrentIndex(j if j >= 0 else 0)
                ctl.setFixedWidth(self._w_ctl)
                ctl.currentIndexChanged.connect(lambda _i, fp=fpath: self._update_count(fp))
            else:
                ctl = QCheckBox(tr("消す", "Remove"))
                ctl.setChecked(saved == "remove")
                ctl.setFixedWidth(self._w_ctl)
                ctl.toggled.connect(lambda _on, fp=fpath: self._update_count(fp))
            ctl.setToolTip(cr.item_tip(item))
            rl.addWidget(ctl)
            title = cr.item_title(item) + (("  " + note) if note else "")
            rl.addWidget(_lab(title, self._w_item, tip=cr.item_tip(item)))
            if item == "fps":
                st = _lab("", self._w_stat)
            elif saved is None:
                st = _lab(tr("未判別", "Undecided"), self._w_stat, "mfmStaleNew")
            else:
                st = _lab(cr.choice_text(item, saved), self._w_stat)
            rl.addWidget(st)
            rl.addStretch(1)
            v.addWidget(row)
            if item != "fps":
                ctls[item] = ctl
                self._editables[fpath].append(row)
        return body

    @staticmethod
    def _extra_value(w):
        if isinstance(w, QCheckBox):
            return "remove" if w.isChecked() else "keep"
        try:
            return w.currentData()
        except Exception:
            return None

    def extra(self, item, fpath=None):
        """項目の部品（fpath を省くと最初のファイル）。テスト・操作用。"""
        for p, d in self._extra_ctls.items():
            if item in d and (fpath is None or os.path.normcase(p) == os.path.normcase(fpath)):
                return d[item]
        return None

    def registration_cleanup(self):
        """(未登録の決定 {項目: 値}, 登録と違う決定 {項目: 値})。開くファイルの部品を優先。"""
        from core import cleanup_rules as cr
        saved = cr.cleanup_rules(self.rules)
        order = [self.info["path"]] + [p for p in self._extra_ctls if p != self.info["path"]]
        first = {}
        for p in order:
            for item, w in self._extra_ctls.get(p, {}).items():
                first.setdefault(item, self._extra_value(w))
        new, changed = {}, {}
        for item, val in first.items():
            if item not in saved:
                new[item] = val
            elif saved[item] != val:
                changed[item] = val
        return new, changed

    def plan_ops(self):
        """[(ファイル, {"plugins", "usd", "techenum", "locknode"})]。参照先が先、開くファイルが最後。"""
        path = self.info["path"]
        files = []
        if self.refs_editable():
            files += list(self.ref_files)
        files.append(path)
        out = []
        for f in files:
            names = [n for n, cb, p in self.rows if p == f and cb.isChecked()]
            ops = {"plugins": names}
            for item, w in self._extra_ctls.get(f, {}).items():
                val = self._extra_value(w)
                if item == "usd":
                    ops["usd"] = val if val in ("remove", "require") else None
                else:
                    ops[item] = (val == "remove")
            if names or ops.get("usd") or ops.get("techenum") or ops.get("locknode"):
                out.append((f, ops))
        return out

    def _sync_refs_editable(self, on):
        for p in self.ref_files:
            for w in self._editables.get(p, []):
                w.setEnabled(bool(on))

    def refs_editable(self):
        """参照先の内容を変えられるか（«参照先も修正» が ON か）。"""
        return bool(self.has_refs and self.refs_cb.isChecked())

    # ── 開閉 ──
    def set_expanded(self, fpath, on):
        body, arrow = self._bodies.get(fpath, (None, None))
        if body is None or arrow is None:
            return
        body.setVisible(bool(on))
        arrow.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

    def set_all_expanded(self, on):
        for p in self.ref_files:
            self.set_expanded(p, on)

    def is_expanded(self, fpath):
        body, _a = self._bodies.get(fpath, (None, None))
        return bool(body is not None and not body.isHidden())

    def _apply_sel(self, kind_, fpath):
        cbs = [cb for _n, cb, _p in self.rows] if fpath is None else self._groups.get(fpath, [])
        for cb in cbs:
            cb.setChecked(True if kind_ == "all" else False if kind_ == "none"
                          else not cb.isChecked())

    # ── 選択 ──
    def select_all(self):
        self._apply_sel("all", None)

    def select_none(self):
        self._apply_sel("none", None)

    def toggle(self):
        self._apply_sel("toggle", None)

    def selected(self):
        return sorted({n for n, cb, _p in self.rows if cb.isChecked()})

    def switch(self, name, fpath=None):
        """name の行の QCheckBox（fpath を省くと最初の行）。テスト・操作用。"""
        for n, cb, p in self.rows:
            if n == name and (fpath is None or os.path.normcase(p) == os.path.normcase(fpath)):
                return cb
        return None

    def registration(self):
        """(未登録の決定 {名前: 削除か}, 登録と違う決定 {名前: 削除か})。
        同じプラグインが複数のファイルにある時は、開くファイルの行を優先する。"""
        first = {}
        for n, cb, _p in self.rows:
            first.setdefault(n, cb.isChecked())
        new, changed = {}, {}
        for n, on in first.items():
            rule = self.rules.get(n.lower())
            if rule is None:
                new[n] = on
            elif bool(rule.get("remove")) != on:
                changed[n] = on
        return new, changed

    # ── 決めた内容 ──
    def plan(self):
        """[(ファイル, [消すプラグイン名])]。参照先が先、開くファイルが最後。参照先は «参照先も修正» が ON の時だけ。"""
        out = []
        path = self.info["path"]
        # 参照先を先に、開くファイルを最後に（ユーザー指示 2026-12-02）
        if getattr(self, "has_refs", False) and getattr(self, "refs_cb", None) is not None \
                and self.refs_cb.isChecked():
            for f in self.ref_files:
                names = [n for n, cb, p in self.rows if p == f and cb.isChecked()]
                if names:
                    out.append((f, names))
        mine = [n for n, cb, p in self.rows if p == path and cb.isChecked()]
        if mine:
            out.append((path, mine))
        return out

    def _run(self):
        self.choice = RUN if self.plan_ops() else SKIP
        self.accept()

    def _skip(self):
        self.choice = SKIP
        self.accept()


def _choice_texts(old, new, item=None):
    """保存の確認の表の «これまで／今回» の文。プラグインは bool、その他の項目は値の文字列。"""
    if item:
        from core import cleanup_rules as cr
        return cr.choice_text(item, old), cr.choice_text(item, new)
    old_t = tr("未判別", "Undecided") if old is None else (tr("削除", "Remove") if old else tr("残す", "Keep"))
    return old_t, (tr("削除", "Remove") if new else tr("残す", "Keep"))


class StaleRegisterDialog(QDialog):
    """今回の «削除／残す» をプリセットに保存するかの確認（表で見せる）。

    ユーザー指示 2026-12-02: «何を登録しようとしているのか分からない»。文言を
    «今回の「削除／残す」の判別をプリセット «…» に保存しますか？» にし、
    プラグインごとに «これまで → 今回» を表で出す。"""

    def __init__(self, preset, rows, parent=None):
        """rows = [(名前, これまで, 今回[, 項目])]。プラグインは None/True/False、
        その他の項目（4 つ目に項目名）は "remove"/"require"/"keep" と None（未判別）。"""
        super().__init__(parent)
        self.setWindowTitle(tr("Maya File Manager — 判別の保存", "Maya File Manager — Save choices"))
        self.setObjectName("mfmStaleRegister")
        apply_window_buttons(self)
        self.setStyleSheet(_qss())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)
        self.message = QLabel(tr("今回の「削除／残す」の判別をプリセット «%s» に保存しますか？",
                                 "Save this time's remove/keep choices to preset \"%s\"?") % preset)
        self.message.setWordWrap(True)
        f = self.message.font()
        f.setBold(True)
        self.message.setFont(f)
        lay.addWidget(self.message)

        fm = self.fontMetrics()
        w_name = min(380, max([_adv(fm, r[0]) for r in rows] + [_adv(fm, tr("項目", "Item"))]) + 20)
        w_st = max(_adv(fm, t) for t in (tr("これまで", "Before"), tr("未判別", "Undecided"),
                                         tr("削除", "Remove"), tr("残す", "Keep"),
                                         tr("B: mayaUsd を読み込む", "B: Load mayaUsd"))) + 18
        table = QFrame()
        table.setObjectName("mfmStaleCard")
        tl = QVBoxLayout(table)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        head, hl = _strip("mfmStaleColHead")
        hl.addWidget(_lab(tr("項目", "Item"), w_name, "mfmStaleHead"))
        hl.addWidget(_lab(tr("これまで", "Before"), w_st, "mfmStaleHead"))
        hl.addWidget(_lab(tr("今回", "Now"), w_st, "mfmStaleHead"))
        hl.addStretch(1)
        tl.addWidget(head)
        inner = QWidget()
        inner.setObjectName("mfmStaleInner")
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        self.row_texts = []
        for i, r in enumerate(rows):
            name, old, new = r[0], r[1], r[2]
            item = r[3] if len(r) > 3 else None
            row = QFrame()
            row.setObjectName("mfmStaleRow")
            row.setProperty("alt", i % 2 == 1)
            row.setFixedHeight(24)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(8, 0, 8, 0)
            rl.setSpacing(10)
            rl.addWidget(_lab(name, w_name))
            old_t, new_t = _choice_texts(old, new, item)
            rl.addWidget(_lab(old_t, w_st, "mfmStaleNew" if old is None else "mfmStaleDim"))
            rl.addWidget(_lab(new_t, w_st, "mfmStaleChanged" if old is not None else None))
            rl.addStretch(1)
            il.addWidget(row)
            self.row_texts.append((name, old_t, new_t))
        il.addStretch(1)
        area = _QtW.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(inner)
        area.setMinimumHeight(min(len(rows), 12) * 24 + 4)
        tl.addWidget(area)
        lay.addWidget(table, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.save_btn = QPushButton(tr("保存", "Save"))
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.accept)
        no = QPushButton(tr("保存しない", "Don't save"))
        no.clicked.connect(self.reject)
        btns.addWidget(self.save_btn)
        btns.addWidget(no)
        lay.addLayout(btns)
        self.setMinimumWidth(max(420, w_name + 2 * w_st + 80))


class StaleProgressDialog(QDialog):
    """記述を消している間の進み具合（何ファイル中の何ファイル目・そのファイルの進み）。

    ユーザー指示 2026-12-02: «何の反応もない状態で処理するのは最悪。参照先を先に
    動かし、その進捗は必ず表示し続ける。何ファイル中の何ファイル目かを出す»。
    終わるまで閉じられない（終わると Maya でシーンを開く）。"""

    def __init__(self, total, kind="open", parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Maya File Manager — シーンクリーンアップ中",
                               "Maya File Manager — Scene cleanup in progress"))
        self.setObjectName("mfmStaleProgress")
        self.setStyleSheet(_qss())
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowFlags((self.windowFlags() | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
                            & ~Qt.WindowCloseButtonHint)
        self._total = max(1, int(total))
        self._running = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        self.step = QLabel("")
        f = self.step.font()
        f.setBold(True)
        self.step.setFont(f)
        lay.addWidget(self.step)
        self.name = QLabel("")
        lay.addWidget(self.name)
        self.path = _lab("", role="mfmStaleDim")
        self.path.setSizePolicy(_QtW.QSizePolicy.Ignored, _QtW.QSizePolicy.Preferred)
        lay.addWidget(self.path)
        self.bar_file = _QtW.QProgressBar()
        self.bar_file.setRange(0, 100)
        self.bar_file.setToolTip(tr("このファイルの書き換え", "This file"))
        lay.addWidget(self.bar_file)
        self.bar_all = _QtW.QProgressBar()
        self.bar_all.setRange(0, self._total)
        self.bar_all.setFormat("%v / %m")
        self.bar_all.setToolTip(tr("全体（ファイル数）", "Overall (files)"))
        lay.addWidget(self.bar_all)
        self.note = _lab(tr("終わると Maya で%sします" % verb_texts(kind)[0],
                            "%s in Maya when done" % verb_texts(kind)[0]), role="mfmStaleDim")
        lay.addWidget(self.note)
        self.setMinimumWidth(520)

    def on_file(self, i, n, fpath, is_top):
        self.step.setText((tr("開くファイル", "File to open") if is_top else tr("参照先", "Reference"))
                          + "  %d / %d" % (i, n))
        self.name.setText(os.path.basename(fpath))
        self.path.setText(fpath)
        self.path.setToolTip(fpath)
        self.bar_file.setValue(0)
        self.bar_all.setValue(i - 1)

    def on_bytes(self, done, total):
        self.bar_file.setValue(int(100 * done / total) if total else 100)

    def finish(self):
        self._running = False
        self.bar_all.setValue(self._total)
        self.bar_file.setValue(100)

    def closeEvent(self, ev):
        if self._running:
            ev.ignore()          # 途中では閉じない（書き換えの途中のファイルを残さない）
            return
        super().closeEvent(ev)

    def keyPressEvent(self, ev):
        if self._running and ev.key() == Qt.Key_Escape:
            return
        super().keyPressEvent(ev)


class StaleBusyDialog(QDialog):
    """点検の間に出す «点検しています» の窓（終わるまで閉じられない。進み具合は分からないので動く帯）。"""

    def __init__(self, path, parent=None, title=None, message=None):
        super().__init__(parent)
        self.setWindowTitle(title or tr("Maya File Manager — シーンクリーンアップ", "Maya File Manager — Scene cleanup"))
        self.setObjectName("mfmStaleBusy")
        self.setStyleSheet(_qss())
        self.setWindowFlags((self.windowFlags() | Qt.CustomizeWindowHint | Qt.WindowTitleHint)
                            & ~Qt.WindowCloseButtonHint)
        self._running = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        head = QLabel(message or tr("シーンを点検しています…", "Checking the scene…"))
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        lay.addWidget(head)
        self.name = QLabel(os.path.basename(str(path)))
        lay.addWidget(self.name)
        self.bar = _QtW.QProgressBar()
        self.bar.setRange(0, 0)            # 動く帯
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        # 点検が長引いた時に抜けられるボタン（実機 2026-12-11: 点検が終わらず、窓が閉じられ
        # なかった）。on_skip / on_cancel を渡した時だけ、少し待ってから出す。
        self.on_skip = None
        self.on_cancel = None
        row = QHBoxLayout()
        row.addStretch(1)
        self.skip_btn = QPushButton(tr("スキップ", "Skip"))
        self.skip_btn.setToolTip(tr("点検をやめて、そのまま開きます", "Stop checking and open as is"))
        self.skip_btn.clicked.connect(lambda: self._fire("on_skip"))
        self.cancel_btn = QPushButton(tr("キャンセル", "Cancel"))
        self.cancel_btn.setToolTip(tr("開くのをやめます", "Do not open"))
        self.cancel_btn.clicked.connect(lambda: self._fire("on_cancel"))
        row.addWidget(self.skip_btn)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)
        self.skip_btn.hide()
        self.cancel_btn.hide()
        self.setMinimumWidth(420)

    def offer_exit(self, on_skip, on_cancel, after_ms=2000):
        """after_ms 後に «スキップ»«キャンセル» を出す（点検がすぐ終われば出ない）。"""
        self.on_skip, self.on_cancel = on_skip, on_cancel
        from core.compat import QTimer

        def _show():
            if self._running:
                self.skip_btn.show()
                self.cancel_btn.show()
        if after_ms <= 0:
            _show()
            return
        t = QTimer(self)                   # 窓と一緒に片付く（閉じた後に呼ばれない）
        t.setSingleShot(True)
        t.timeout.connect(_show)
        t.start(int(after_ms))
        self._exit_timer = t

    def _fire(self, name):
        fn = getattr(self, name, None)
        if fn is not None:
            fn()

    def finish(self):
        self._running = False
        self._no_restore = True          # コンパクトから開いた時に出し直さない（2026-12-18）
        self.close()
        self.hide()
        self.deleteLater()

    def closeEvent(self, ev):
        if self._running:
            ev.ignore()
            return
        super().closeEvent(ev)

    def keyPressEvent(self, ev):
        if self._running and ev.key() == Qt.Key_Escape:
            return
        super().keyPressEvent(ev)


class StalePump(QObject):
    """別スレッドの進み具合を UI スレッドへ渡す。"""
    sig = Signal(object)


def maya_progress_code(op, n=0, i=0, status=""):
    """Maya 側の進み具合の窓（1 行の Python）。op = start / step / end。"""
    if op == "start":
        return ("import maya.cmds as cmds; cmds.progressWindow(endProgress=True); "
                "cmds.progressWindow(title=%r, status=%r, min=0, max=%d, progress=0, isInterruptable=False)"
                % ("Maya File Manager", status, max(1, int(n))))
    if op == "step":
        return ("import maya.cmds as cmds; cmds.progressWindow(e=True, progress=%d, status=%r)"
                % (int(i), status))
    return "import maya.cmds as cmds; cmds.progressWindow(endProgress=True)"
