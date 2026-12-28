# -*- coding: utf-8 -*-
"""r158（ユーザー指示 2026-12-02）: この PC に無いプラグインの記述を、開く前に消せる。

Maya は «requires» に書かれたプラグインを、PC に入っていればオートロードの設定に
関係なく読み込み、入っていない時だけ «Plug-in … was not found» のエラーを出す。
開く・インポート・リファレンスの前に一覧を出し、選んだ記述をファイルから消す。
"""
import io
import os
import struct

from _common import *  # noqa: F401,F403
from _common import app, sm, tmpdir, finish, run, QTest
from core import stale_plugins as sp
from core.compat import QLabel
from core.compat import QtWidgets as _QtW

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


MA = (
    '//Maya ASCII 2027 scene\n'
    '//Name: shot.ma\n'
    'file -rdi 1 -ns "chr" -rfn "chrRN"\n'
    '\t\t -typ "mayaAscii" "%(ref)s";\n'
    'file -r -ns "chr" -dr 1 -rfn "chrRN" -typ "mayaAscii" "%(ref)s";\n'
    'requires maya "2027";\n'
    'requires -nodeType "aiOptions" -nodeType "aiAOVDriver"\n'
    '\t\t "mtoa" "5.6.1.1";\n'
    'requires "oldRender2011" "6.0.2";\n'
    'requires -nodeType "fooNode" "fooPlug" "1.0";\n'
    'currentUnit -l centimeter -a degree -t film;\n'
    'fileInfo "application" "maya";\n'
    'createNode transform -n "keep";\n'
    '\tsetAttr ".t" -type "double3" 1 2 3 ;\n'
    'requires "notHeader" "1";\n'          # 本文の中の同じ文字は触らない
    '// End of shot.ma\n')
REF = ('//Maya ASCII 2027 scene\nrequires maya "2027";\n'
       'requires "oldRender2011" "6.0.2";\nrequires "refOnlyOld" "1.0";\n'
       'createNode transform -n "r";\n')


def _leaf(tag, data, a=8):
    pad = (len(data) + a - 1) // a * a
    return tag + b"\0" * 4 + struct.pack(">Q", len(data)) + data + b"\0" * (pad - len(data))


def _group(typ, kids):
    body = typ + b"".join(kids)
    return b"FOR8" + b"\0" * 4 + struct.pack(">Q", len(body)) + body


def _mb(plugs):
    head = _group(b"HEAD", [_leaf(b"VERS", b"2027\0")] +
                  [_leaf(b"PLUG", n.encode() + b"\0" + b"1.0\0") for n in plugs] +
                  [_leaf(b"FINF", b"application\0maya\0")])
    xf = _group(b"XFRM", [_leaf(b"CREA", b"\x00" * 3 + b"keepNode\0")])
    body = b"Maya" + head + xf
    return b"FOR8" + b"\0" * 4 + struct.pack(">Q", len(body)) + body


def s1():
    d = tmpdir()
    ref = os.path.join(d, "ref.ma").replace("\\", "/")
    io.open(ref, "w", encoding="utf-8", newline="\n").write(REF)
    shot = os.path.join(d, "shot.ma")
    io.open(shot, "w", encoding="utf-8", newline="\n").write(MA % {"ref": ref})

    # ── 1) 読み取り ──────────────────────────────────────────
    lines = sp.read_header(shot)
    names = [n for n, _s, _e in sp.requires_of(lines)]
    check(names == ["mtoa", "oldRender2011", "fooPlug"],
          "requires を読む（maya と本文は除く・複数行も読む）（%r）" % names)
    refs = sp.references_of(lines, shot)
    check(len(refs) == 1 and os.path.normcase(refs[0]) == os.path.normcase(os.path.normpath(ref)),
          "参照先をフルパスで（重複なし）（%r）" % refs)

    info = sp.check(shot, {"mtoa"})
    check(info and info["top"] == ["oldRender2011", "fooPlug"], "入っていないものだけ（%r）" % (info,))
    check(info and set(info["refs"]) == {"oldRender2011", "refOnlyOld"}
          and info["refs"]["oldRender2011"] == [refs[0]],
          "参照先に書かれているものと、参照先だけのものを拾う（%r）" % (info and info["refs"],))
    check(sp.check(shot, {"mtoa", "oldrender2011", "fooplug", "refonlyold"}) is None,
          "全部入っていれば何も出さない")
    check(sp.check(os.path.join(d, "x.fbx"), set()) is None, "シーン以外は見ない")

    # commandPort は 1 行 = 1 命令。改行が入ると Maya が実行できず一覧が取れない
    # （実機 2026-12-02: 点検が飛ばされて一覧が出なかった）
    check("\n" not in sp.AVAIL_CODE and "\r" not in sp.AVAIL_CODE,
          "使えるプラグインを聞く式は 1 行（commandPort で実行できる）")
    compile(sp.AVAIL_CODE, "<avail>", "eval")
    check(sp.parse_avail('MFMPLUGS:["mtoa", "turtle"]') == {"mtoa", "turtle"}, "返事を読める")

    # ── 2) .ma から消す（本文は 1 バイトも変えない）──────────────────
    before = io.open(shot, "rb").read()
    n = sp.remove_requires(shot, ["oldRender2011", "mtoa"])
    after = io.open(shot, "rb").read()
    check(n == 2, "選んだ記述を消す（%d）" % n)
    check(b"oldRender2011" not in after and b'"mtoa"' not in after and b"fooPlug" in after,
          "選ばなかった記述は残る")
    tail = before[before.index(b"createNode"):]
    check(after.endswith(tail), "本文（createNode 以降）は 1 バイトも変わらない")
    check(not os.path.exists(shot + ".mfmtmp"), "一時ファイルが残らない")

    # ── 3) .mb から消す ──────────────────────────────────────
    mb = os.path.join(d, "asset.mb")
    io.open(mb, "wb").write(_mb(["oldRender2011", "mtoa", "refOnlyOld"]))
    got = [x[0] for x in sp.requires_of_mb(mb)]
    check(got == ["oldRender2011", "mtoa", "refOnlyOld"], ".mb の PLUG を読む（%r）" % got)
    sp.remove_requires_mb(mb, ["oldRender2011", "refOnlyOld"])
    data = io.open(mb, "rb").read()
    check([x[0] for x in sp.requires_of_mb(mb)] == ["mtoa"], ".mb から選んだものだけ消す")
    check(struct.unpack(">Q", data[8:16])[0] == len(data) - 16, "全体の大きさを書き直す")
    check(b"keepNode" in data and b"FINF" in data, "残りのかたまりはそのまま")
    # 2026-12-17: HEAD が最初の子でない／PLUG が HEAD の中の入れ子のグループにある .mb
    def _list(kids):
        body = b"PLGS" + b"".join(kids)
        return b"LIS8" + b"\0" * 4 + struct.pack(">Q", len(body)) + body
    head2 = _group(b"HEAD", [_leaf(b"VERS", b"2027\0"),
                             _list([_leaf(b"PLUG", b"deepOld\0" + b"1.0\0"), _leaf(b"PLUG", b"mtoa\0" + b"5\0")]),
                             _leaf(b"PLUG", b"topOld\0" + b"1\0")])
    body2 = b"Maya" + _leaf(b"INFO", b"x\0") + head2 + _group(b"XFRM", [_leaf(b"CREA", b"keep2\0")])
    mb2 = os.path.join(d, "asset2.mb")
    io.open(mb2, "wb").write(b"FOR8" + b"\0" * 4 + struct.pack(">Q", len(body2)) + body2)
    got = [x[0] for x in sp.requires_of_mb(mb2)]
    check(got == ["deepOld", "mtoa", "topOld"], ".mb: HEAD の位置・入れ子に関わらず PLUG を読む（%r）" % got)
    sp.remove_requires_mb(mb2, ["deepOld", "topOld"])
    data2 = io.open(mb2, "rb").read()
    check([x[0] for x in sp.requires_of_mb(mb2)] == ["mtoa"], ".mb: 入れ子の PLUG も消せる")
    check(struct.unpack(">Q", data2[8:16])[0] == len(data2) - 16 and b"keep2" in data2,
          ".mb: 入れ子のグループの大きさも直し、残りはそのまま")
    # 2026-12-18（ユーザー報告の .mb 2 本）: 無いプラグインは参照先にある。.mb の参照（HEAD の外の
    # FRDI / FREF のグループ）を辿り、参照先の «無いプラグイン» を見つける
    refmb = os.path.join(d, "common.mb").replace("\\", "/")
    io.open(refmb, "wb").write(_mb(["refOldA", "refOldB", "mtoa"]))
    def _refgrp(tag, path):
        return _group(tag, [_leaf(tag, b"\x00\x00\x00\x01" + path.encode() + b"\x00ns\x00RN\x00")])
    body3 = (b"Maya" + _group(b"HEAD", [_leaf(b"VERS", b"2027\0"), _leaf(b"PLUG", b"mtoa\0" + b"5\0")])
             + _refgrp(b"FRDI", refmb) + _refgrp(b"FREF", refmb) + _group(b"XFRM", [_leaf(b"CREA", b"k3\0")]))
    mb3 = os.path.join(d, "shot3.mb")
    io.open(mb3, "wb").write(b"FOR8" + b"\0" * 4 + struct.pack(">Q", len(body3)) + body3)
    check([os.path.normcase(p) for p in sp.references_of_mb(mb3)] == [os.path.normcase(os.path.normpath(refmb))],
          ".mb の参照先を読む（%r）" % sp.references_of_mb(mb3))
    info3 = sp.check(mb3, ["mtoa"])
    check(info3 is not None and info3["top"] == [] and
          sorted(info3["refs"]) == ["refOldA", "refOldB"],
          ".mb: 自分に無くても参照先の無いプラグインでクリーンアップが出る（%r）" % (info3,))

    # ── 4) 一覧の窓 ───────────────────────────────────────────
    from ui import stale_plugin_dialog as spd
    info = sp.check(shot, {"mtoa"})
    dlg = spd.StalePluginDialog(info, "open")
    # 分け方: «このファイル» と «参照先»（参照先はファイルごと）
    mine = [n for n, _c, p in dlg.rows if p == shot]
    theirs = [(n, os.path.basename(p)) for n, _c, p in dlg.rows if p != shot]
    check(mine == ["fooPlug"], "このファイルのプラグイン（2) で消した後なので fooPlug だけ）（%r）" % mine)
    check(sorted(theirs) == [("oldRender2011", "ref.ma"), ("refOnlyOld", "ref.ma")],
          "参照先はファイルごとに並ぶ（%r）" % theirs)
    check(dlg.skip_btn.text() in ("削除せず開く", "Open without removing"), "«削除せず開く»")
    ref_cb = dlg.switch("refOnlyOld")
    check(not dlg.refs_cb.isChecked() and not ref_cb.isEnabled(),
          "«参照先も修正» が OFF の間は参照先のスイッチを変えられない")
    # OFF でも開閉と見ることはできる（2026-12-04 の指摘）
    dlg.set_expanded(refs[0], False)
    check(dlg.refs_frame.isEnabled() and not dlg.is_expanded(refs[0]),
          "OFF でも参照先のカードを開閉できる")
    dlg.set_expanded(refs[0], True)
    check(dlg.is_expanded(refs[0]), "OFF でも開ける")
    dlg.refs_cb.setChecked(True)
    check(ref_cb.isEnabled(), "ON にすると参照先のスイッチを変えられる")
    dlg.refs_cb.setChecked(False)
    labels = [w.text() for w in dlg.refs_frame.findChildren(QLabel)]
    i = labels.index("ref.ma")
    check(labels[i + 1] == "chr" and labels[i + 2].endswith("ref.ma"),
          "参照先の見出しは «ファイル名・namespace・フルパス» の順（%r）" % labels[i:i + 3])
    # 見出しはファイルの表とプラグインの表にそれぞれある（2026-12-02 の指摘）
    check(labels[:3] in (["ファイル", "namespace", "フルパス"], ["File", "namespace", "Full path"]),
          "参照先の枠の一番上はファイルの表の見出し（%r）" % labels[:3])
    plug_heads = sum(1 for t in labels if t in ("プラグイン", "Plug-in"))
    check(plug_heads == len(dlg.ref_files), "参照先のプラグインの表に、ファイルごとの見出しがある（%d）" % plug_heads)
    all_labels = [w.text() for w in dlg.findChildren(QLabel)]
    check(sum(1 for t in all_labels if t in ("フルパス", "Full path")) == 2,
          "開くファイルの側にもファイルの表の見出しがある")
    # 仕切り: ファイルごとのカードと見出しの帯（2026-12-02 «仕切りも何もなく»）
    cards = dlg.findChildren(_QtW.QFrame, "mfmStaleCard")
    check(len(cards) == 1 + len(dlg.ref_files), "ファイルごとにカードがある（%d）" % len(cards))
    check(len(dlg.findChildren(_QtW.QFrame, "mfmStaleColHead")) == 2 + 1 + len(dlg.ref_files),
          "見出しの帯（ファイルの表 2 ＋ プラグインの表 ファイル数）")
    # 参照先はファイルごとに閉じられる（同上 «閉じられなくなっていて»）
    dlg.refs_cb.setChecked(True)
    dlg.set_expanded(refs[0], False)
    check(not dlg.is_expanded(refs[0]), "参照先のカードを閉じられる")
    dlg.set_all_expanded(True)
    check(dlg.is_expanded(refs[0]), "すべて開く")
    dlg.refs_cb.setChecked(False)
    mine_labels = [w.text() for w in dlg.findChildren(QLabel)]
    check("このファイル" not in mine_labels and "This file" not in mine_labels, "«このファイル» の言葉は無い")
    w0 = dlg.width()
    dlg.select_all()
    app.processEvents()
    check(dlg.width() == w0, "全選択で窓が広がらない（%d → %d）" % (w0, dlg.width()))
    dlg.select_none()
    dlg.switch("fooPlug").setChecked(True)
    check(dict(dlg.plan()).get(shot) == ["fooPlug"], "ON にした記述が書き換えの対象になる")
    dlg.switch("refOnlyOld").setChecked(True)
    check(all("ref.ma" not in k for k in dict(dlg.plan())),
          "参照先のスイッチが ON でも «参照先も修正» が OFF なら扱わない")
    dlg._apply_sel("none", refs[0])
    check(not dlg.switch("refOnlyOld").isChecked() and dlg.switch("fooPlug").isChecked(),
          "ファイルごとの選択ボタンはそのファイルの行だけ")
    dlg.switch("fooPlug").setChecked(False)
    dlg.select_none()
    check(dlg.selected() == [], "全解除")
    dlg.toggle()
    check(all(cb.isChecked() for _n, cb, _p in dlg.rows), "選択トグル")
    dlg.select_none()
    dlg._run()
    check(dlg.choice == spd.SKIP, "何も選ばずに実行 → 削除せず開くと同じ")
    dlg2 = spd.StalePluginDialog(info, "reference")
    dlg2.select_all()
    dlg2.refs_cb.setChecked(True)
    plan = dict(dlg2.plan())
    check(os.path.normcase(shot) in {os.path.normcase(k) for k in plan}
          and any("ref.ma" in k for k in plan), "«参照先も修正» で参照先も直す（%r）" % plan)
    order = [os.path.basename(k) for k, _v in dlg2.plan()]
    check(order[-1] == "shot.ma" and order[0] == "ref.ma",
          "参照先を先に、開くファイルを最後に直す（%r）" % order)
    # 保存の確認の窓: 文言と «これまで → 今回» の表（2026-12-02 の指摘）
    rd = spd.StaleRegisterDialog("MM", [("fooPlug", None, True), ("oldRender2011", False, True)])
    check(rd.message.text() in ("今回の「削除／残す」の判別をプリセット «MM» に保存しますか？",
                                'Save this time\'s remove/keep choices to preset "MM"?'),
          "保存の確認の文言（%r）" % rd.message.text())
    check([r[1] for r in rd.row_texts] in (["未判別", "残す"], ["Undecided", "Keep"]),
          "これまでの扱いを表で出す（%r）" % rd.row_texts)
    rd.close()
    # 進み具合の窓: 何ファイル中の何ファイル目か
    pd = spd.StaleProgressDialog(3)
    pd.on_file(2, 3, refs[0], False)
    check(pd.step.text().endswith("2 / 3") and pd.bar_all.value() == 1 and pd.name.text() == "ref.ma",
          "進み具合: 参照先 2 / 3（%r）" % pd.step.text())
    pd.on_bytes(50, 100)
    check(pd.bar_file.value() == 50, "ファイルの中の進み具合")
    pd.finish()
    pd.close()
    dlg2.refs_cb.setChecked(False)
    check(all("ref.ma" not in k for k in dict(dlg2.plan())), "既定は開くファイルだけ")

    # ── 5) Manager の流れ（開く前に聞き、直してから開く）──────────────
    from ui.main_window import MainWindow
    sm.set("stale_plugin_check", None, save=False)
    w = MainWindow(settings_manager=sm)
    # 既定は OFF（ユーザー指示 2026-12-05）。ヘッダの 2 段目にスイッチ
    cb = w._action_blk.cleanup_cb
    check(not cb.isChecked(), "シーンクリーンアップは既定で OFF")
    off_go = []
    w._stale_gate(shot, "open", lambda: off_go.append("go"))
    check(off_go == ["go"], "OFF の時は点検せずにそのまま開く")
    g = w._action_blk.layout()
    pos = {name: g.getItemPosition(g.indexOf(wd)) for name, wd in
           (("click", w._action_blk.click_combo), ("dnd", w._action_blk.dnd_combo),
            ("cleanup", cb.parentWidget()))}
    check(pos["click"][0] == pos["dnd"][0] == 0 and pos["cleanup"][0] == 1,
          "クリック動作と D&D 動作は 1 段目に並び、2 段目にスイッチ（%r）" % pos)
    rl = cb.parentWidget().layout()
    row = [rl.itemAt(i).widget() for i in range(rl.count())]
    row = [x for x in row if x is not None and not x.isHidden()]        # Update は新しい版がある時だけ出る
    check(row[-2:] == [w._action_blk.cleanup_label, cb],
          "スイッチは右端、そのすぐ左がラベル（2026-12-05 の指摘）")
    cb.setChecked(True)
    check(sm.get("stale_plugin_check") is True, "スイッチで ON にすると設定に入る")
    quick = []
    # 実機の Maya（20261 等）には絶対に聞かない。«聞けなかった» を差し替えで作る
    # （以前は環境任せで、開いている Maya に聞いて一覧の窓を出していた）。
    w._maya_avail_plugins = lambda *a, **k: None
    maya_prog = []
    w._stale_maya_progress = lambda op, *a, **k: maya_prog.append(op)   # 実機の Maya へ送らない
    w._stale_gate(shot, "open", lambda: quick.append("go"))
    for _i in range(160):
        QTest.qWait(25)
        if quick:
            break
    check(quick == ["go"], "Maya に聞けない時は点検せずに開く（止まらない）")
    # 点検の間は «点検しています» の窓を出す（実機 2026-12-05 の指摘）
    from ui import stale_plugin_dialog as _spd
    busy_seen = []
    _bshow = _spd.StaleBusyDialog.show
    _spd.StaleBusyDialog.show = lambda self: (busy_seen.append(self.name.text()), _bshow(self))[1]
    slow_go = []
    w._maya_avail_plugins = lambda *a, **k: (QTest.qWait(0), None)[1]
    w._stale_gate(shot, "open", lambda: slow_go.append("go"))
    for _i in range(80):
        QTest.qWait(25)
        if slow_go:
            break
    _spd.StaleBusyDialog.show = _bshow
    check(busy_seen == ["shot.ma"] and slow_go == ["go"]
          and not any(x.isVisible() for x in app.topLevelWidgets() if isinstance(x, _spd.StaleBusyDialog)),
          "点検の間は «点検しています» を出し、終わったら閉じる（%r）" % busy_seen)
    # 点検が終わらなくても必ず抜けられる（実機 2026-12-11: 参照の多い大きなシーンで «点検しています» が
    # 出たまま終わらなかった）。時間切れで開く／«スキップ» で開く／«キャンセル» で開かない。
    # 遅れて届いた点検の結果は捨てる（一覧を出さない・2 回開かない）。
    import threading as _th
    from core import scene_cleanup as _scm
    _orig_check = _scm.check
    _orig_to, _orig_ex = w.STALE_CHECK_TIMEOUT_MS, w.STALE_CHECK_EXIT_MS
    releases = []

    def _hang(path, avail, *a, **k):
        ev = _th.Event()
        releases.append(ev)
        ev.wait(30)
        return {"path": path, "top": ["lateOnly"], "refs": {}, "complete": True, "extras": {}}
    _late_dialogs = []
    _orig_spd_exec = _spd.StalePluginDialog.exec
    _spd.StalePluginDialog.exec = lambda self: (_late_dialogs.append(1), 0)[1]

    def _busy_list():
        return [x for x in app.topLevelWidgets() if isinstance(x, _spd.StaleBusyDialog) and x.isVisible()]
    try:
        _scm.check = _hang
        w._maya_avail_plugins = lambda *a, **k: {"mtoa"}
        w.STALE_CHECK_TIMEOUT_MS, w.STALE_CHECK_EXIT_MS = 700, 100
        hung = []
        w._stale_gate(shot, "open", lambda: hung.append("go"))
        for _i in range(80):
            QTest.qWait(25)
            if hung:
                break
        check(hung == ["go"] and not _busy_list(), "点検が終わらない時は時間切れで点検せずに開き、窓を閉じる（%r）" % hung)
        for ev in releases:
            ev.set()
        QTest.qWait(300)
        check(hung == ["go"] and not _late_dialogs, "時間切れの後に届いた結果は捨てる（2 回開かない・一覧を出さない）")
        # «スキップ»
        w.STALE_CHECK_TIMEOUT_MS = 20000
        skipped = []
        w._stale_gate(shot, "open", lambda: skipped.append("go"))
        bl = []
        for _i in range(40):
            QTest.qWait(25)
            bl = _busy_list()
            if bl and bl[0].skip_btn.isVisible():
                break
        check(bl and bl[0].skip_btn.isVisible() and bl[0].cancel_btn.isVisible(),
              "点検が長引くと «スキップ»«キャンセル» が出る")
        if bl:
            bl[0].skip_btn.click()
        QTest.qWait(100)
        check(skipped == ["go"] and not _busy_list(), "«スキップ» → 点検をやめて開く")
        # «キャンセル»
        cancelled = []
        w._stale_gate(shot, "open", lambda: cancelled.append("go"))
        bl = []
        for _i in range(40):
            QTest.qWait(25)
            bl = _busy_list()
            if bl and bl[0].cancel_btn.isVisible():
                break
        if bl:
            bl[0].cancel_btn.click()
        QTest.qWait(100)
        check(cancelled == [] and not _busy_list(), "«キャンセル» → 開かず、窓を閉じる")
        for ev in releases:
            ev.set()
        QTest.qWait(300)
        check(skipped == ["go"] and cancelled == [] and not _late_dialogs,
              "スキップ・キャンセルの後に届いた結果も捨てる")
        # すぐ終わる点検ではボタンを出さない
        _scm.check = lambda path, avail, *a, **k: None
        w.STALE_CHECK_EXIT_MS = 2000
        fast, fast_btn = [], []
        w._stale_gate(shot, "open", lambda: fast.append("go"))
        for _i in range(40):
            QTest.qWait(25)
            if fast:
                break
        check(fast == ["go"] and not _busy_list(), "すぐ終わる点検はボタンを出さずに開く")
    finally:
        for ev in releases:
            ev.set()
        _scm.check = _orig_check
        _spd.StalePluginDialog.exec = _orig_spd_exec
        w.STALE_CHECK_TIMEOUT_MS, w.STALE_CHECK_EXIT_MS = _orig_to, _orig_ex
    # «オンラインのみ» のファイルは点検で読まない（読むとダウンロードが始まり止まる）
    from core import cloud_state as _cs
    _orig_online = _cs.is_online_only
    try:
        _cs.is_online_only = lambda p: True
        check(_scm.scan_ma(shot, is_ref=True) == {"usd": False, "techenum": 0, "locknode": 0, "unit": ""},
              "オンラインのみの .ma は中身を読まない")
        f2, done2 = sp.sources([shot], ["fooPlug"], avail={"mtoa"})
        check(f2 == {} and done2, "オンラインのみの参照先はプラグインの点検でも読まない（%r）" % (f2,))
    finally:
        _cs.is_online_only = _orig_online
    # 最初の 1 回（一覧をまだ覚えていない時）も点検する（実機 2026-12-02 の指摘）
    asked_avail = []
    w._maya_avail_plugins = lambda *a, **k: (asked_avail.append(1), {"mtoa"})[1]
    reg_asks = []
    w._ask_register_stale = lambda preset, lines: (reg_asks.append((preset, lines)), False)[1]
    opened = []
    answers = []
    _exec = spd.StalePluginDialog.exec

    def _fake_exec(self):
        a = answers.pop(0)
        if a == "run":
            self.select_all()
            self._run()
        elif a == "skip":
            self._skip()
        else:
            self.reject()
        return 1
    spd.StalePluginDialog.exec = _fake_exec
    try:
        def _wait(cond, ms=4000):
            for _i in range(ms // 25):
                QTest.qWait(25)
                if cond():
                    return True
            return False
        io.open(shot, "w", encoding="utf-8", newline="\n").write(MA % {"ref": ref})
        answers[:] = ["cancel"]
        w._stale_gate(shot, "open", lambda: opened.append("go"))
        _wait(lambda: not answers, 3000)
        QTest.qWait(200)
        check(opened == [], "キャンセル → 開かない")
        answers[:] = ["skip"]
        b0 = io.open(shot, "rb").read()
        w._stale_gate(shot, "open", lambda: opened.append("go"))
        _wait(lambda: opened)
        check(opened == ["go"] and io.open(shot, "rb").read() == b0, "削除せず開く → 何もせず開く")
        opened.clear()
        answers[:] = ["run"]
        w._stale_gate(shot, "open", lambda: opened.append("go"))
        _wait(lambda: opened)
        txt = io.open(shot, encoding="utf-8").read()
        check(opened == ["go"] and "fooPlug" not in txt and "oldRender2011" not in txt.split("createNode")[0],
              "実行 → 記述を消してから開く")
        check(maya_prog[:1] == ["start"] and maya_prog[-1:] == ["end"] and "step" in maya_prog,
              "Maya にも進み具合を出し、終わったら閉じる（%r）" % maya_prog)
        # 読み取り専用はチェックアウト等を先に聞く
        io.open(shot, "w", encoding="utf-8", newline="\n").write(MA % {"ref": ref})
        os.chmod(shot, 0o444)
        asked = []
        w._ask_readonly_then = lambda p, proceed, note="", declined=None, **k: (
            asked.append(p), declined())
        opened.clear()
        answers[:] = ["run"]
        w._stale_gate(shot, "open", lambda: opened.append("go"))
        _wait(lambda: opened)
        check(asked and opened == ["go"] and "fooPlug" in io.open(shot, encoding="utf-8").read(),
              "読み取り専用は先に聞き、断ったら直さずに開く")
        os.chmod(shot, 0o644)
        # _dcc_open が関所を通る
        seen = []
        w._stale_gate = lambda p, k, go: seen.append((os.path.basename(p), k))
        # つながっている Maya がある時（いない時は、起動した Maya に聞いてから点検する。test_standby が見る）
        w._maya_answers = lambda: True
        w._dcc_open(shot, "maya")
        w._dcc_import(shot, "maya")
        w._dcc_reference(shot, "maya", ask_ns=False)
        check(seen == [("shot.ma", "open"), ("shot.ma", "import"), ("shot.ma", "reference")],
              "開く・インポート・リファレンスの前に点検する（%r）" % seen)
        check(reg_asks, "未判別があれば登録するかを聞く（%d 回）" % len(reg_asks))
        check(asked_avail, "最初の 1 回も一覧を聞いてから点検する")
        # ── 6) プリセットへの登録 ──────────────────────────────────
        sm.save_stale_rules("default", {"fooplug": {"name": "fooPlug", "remove": True},
                                        "oldrender2011": {"name": "oldRender2011", "remove": False}})
        rules = sm.get_stale_rules("default")
        io.open(shot, "w", encoding="utf-8", newline="\n").write(MA % {"ref": ref})
        info = sp.check(shot, {"mtoa"})
        dlg3 = spd.StalePluginDialog(info, "open", rules=rules, preset="default")
        st = {}
        for n, cb, _p in dlg3.rows:
            st.setdefault(n, cb.isChecked())
        allt = [w.text() for w in dlg3.findChildren(QLabel)]
        txt = {"refOnlyOld": "未判別" if allt.count("未判別") + allt.count("Undecided") >= 1 else ""}
        check(st.get("fooPlug") is True and st.get("oldRender2011") is False,
              "登録済みは «削除＝ON／残す＝OFF» で出る（%r）" % st)
        check(st.get("refOnlyOld") is False and ("未判別" in txt["refOnlyOld"] or "undecided" in txt["refOnlyOld"]),
              "未登録は «未判別» と出て OFF（%r）" % txt)
        dlg3.switch("oldRender2011").setChecked(True)
        new, changed = dlg3.registration()
        check(new == {"refOnlyOld": False} and changed == {"oldRender2011": True},
              "未判別の決定と、登録と違う決定を分けて返す（%r / %r）" % (new, changed))
        w._ask_register_stale = lambda preset, rows: (reg_rows.append(rows), True)[1]
        reg_rows = []
        w._stale_maybe_register(dlg3, "default", rules)
        check(reg_rows and sorted(reg_rows[0]) == [("oldRender2011", False, True), ("refOnlyOld", None, False)],
              "保存の確認には «名前・これまで・今回» を渡す（%r）" % reg_rows)
        r2 = sm.get_stale_rules("default")
        check(r2.get("refonlyold", {}).get("remove") is False and r2["oldrender2011"]["remove"] is True,
              "登録・更新するとプリセットに保存される（%r）" % r2)
        check(sm.get_stale_rules("other") == {}, "別のプリセットには紐づかない")
        # プリセットの設定から解除できる
        from ui.quick_nav_editor import QuickNavPresetEditor as QuickNavEditor
        ed = QuickNavEditor(sm)
        ed._load_stale_for("default")
        tabs = [ed._tabs.tabText(i) for i in range(ed._tabs.count())]
        check("シーンクリーンアップ" in tabs or "Scene cleanup" in tabs,
              "設定のタブ名は «シーンクリーンアップ»（%r）" % tabs)
        keys = [r.property("stale_key") for r in ed._stale_rows]
        check(set(keys) == {"fooplug", "oldrender2011", "refonlyold"}, "設定のプラグイン欄に並ぶ（%r）" % keys)
        ed._current_preset = "default"
        ed._remove_stale_row(ed._stale_rows[0])
        ed._stash_stale()
        sm.save_stale_rules("default", ed._stale_draft["default"])
        check(len(sm.get_stale_rules("default")) == 2, "解除できる")
        ed.close()
        # 設定の書き出しに入る
        from core import settings_share as ss
        snap = ss.snapshot_preset(sm, "default") if "default" in sm.get_quick_nav_presets() else None
        check(snap is None or snap.get("stale_plugins"), "プリセットの書き出しに含まれる")
    finally:
        spd.StalePluginDialog.exec = _exec
        w.close()
    finish(not fails)


run(s1, delay=300)
