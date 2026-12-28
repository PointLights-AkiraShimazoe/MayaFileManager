# -*- coding: utf-8 -*-
"""最前面表示の «お守り役»（r146、ユーザー報告 2026-10-11）。

何を直すものか
--------------
Windows の TOPMOST は «TOPMOST でない窓は、TOPMOST の窓より上に来られない»
という規則で動く。本体だけを最前面にすると、本体から開いた

    * 削除の確認（QMessageBox）
    * 保存ダイアログ・フォルダ選択（QFileDialog）
    * 進捗ダイアログ（QProgressDialog）
    * 自作のエディタ類

が **本体の裏** で開く。モーダルなら入力はすべてそこで止まるので、
ユーザーから見ると «削除も、エクスプローラーで表示も、保存も、何を押しても
無反応»。r145 までの «コンパクトモードに入ると最前面表示も入る» 仕様と
合わさって、気づかないうちにこの状態へ落ちていた。

やり方
------
本体と «自分が上げた窓» だけを見張り、手前の座を譲った時（＝別の窓が出た時）に、
本体から出た窓を探して同じ TOPMOST に揃える。SetWindowPos を使うので
ウィンドウは作り直されず、ちらつきも位置飛びも起きない。
QApplication には掛けない: Maya の中では Maya の全部品の出来事が Python を通り、
関係ない部品に触れてしまう（2026-12-26）。
最前面表示を切った時は、本体と «自分が上げた窓» をまとめて戻す。
"""
from core.diag import swallow as _swallow

from core.compat import QApplication, QDialog, QObject, QTimer, QtCore, is_alive
from ui.own_windows import child_windows


class TopmostKeeper(QObject):

    def __init__(self, win):
        super().__init__(win)
        self._win = win
        self._active = False
        self._raised = []        # 自分が最前面へ上げた窓（弱参照は使わない）

    # ── 入切 ─────────────────────────────────────────────────────
    def set_active(self, on: bool):
        on = bool(on)
        if on == self._active:
            return
        self._active = on
        if on:
            self._win.installEventFilter(self)
            self._sweep()
        else:
            self._win.removeEventFilter(self)
            for w in list(self._raised):
                if is_alive(w):
                    w.removeEventFilter(self)
                    self._lift(w, False)
            self._raised = []

    # ── 本体 ─────────────────────────────────────────────────────
    def _top_levels(self):
        """本体から出た窓と、親の無い «確認の窓»（QMessageBox の静的関数など）。"""
        out = child_windows(self._win)
        m = QApplication.activeModalWidget()
        # 親がある物は、上で見つかる自分の窓か、Maya・ほかのツールの窓
        if isinstance(m, QDialog) and m.parent() is None and m not in out:
            out.append(m)
        return out

    def _sweep(self):
        if not self._active or not is_alive(self._win):
            return
        try:
            self._raised = [w for w in self._raised if is_alive(w)]
            for w in self._top_levels():
                if w not in self._raised:
                    self._lift(w)
        except Exception as _e:
            _swallow(_e, "ui/topmost_keeper.py _sweep")

    def _lift(self, w, on=True):
        try:
            from core.win_topmost import set_topmost
            if not set_topmost(w, on):
                return
            if on:
                if all(x is not w for x in self._raised):
                    self._raised.append(w)
                    w.installEventFilter(self)     # この窓から出る窓も拾う
            else:
                self._raised = [x for x in self._raised if x is not w]
        except Exception as _e:
            _swallow(_e, "ui/topmost_keeper.py _lift")

    _YIELD = (QtCore.QEvent.WindowBlocked, QtCore.QEvent.WindowDeactivate)

    def eventFilter(self, obj, ev):
        try:
            if self._active and ev.type() in self._YIELD:
                # 出てくる窓の HWND がまだ無いことがあるので次の回へ逃がす
                QTimer.singleShot(0, self._sweep)
        except Exception as _e:
            _swallow(_e, "ui/topmost_keeper.py eventFilter")
        return False
