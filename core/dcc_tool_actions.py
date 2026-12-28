"""接続中の Maya に入っているツールで増える右クリック（2026-12-16 ユーザー指示）。

方針: ユーザーが自由に足すもの（core/user_menus.py）ではなく、島添さんの依頼ごとに
開発側で 1 件ずつ足していく «標準の対応表»。

■ 1 件の足し方（これだけで右クリックに出る）
  1. 下の ACTIONS に dict を 1 つ足す
       id     : 重複しない名前（ログ・テスト用）
       tool   : メニューに出すツール名（例 "mGear"）
       label  : (日本語, 英語) のメニュー名
       exts   : 対象の拡張子（小文字・ドット付き）
       single : True なら 1 ファイル選択の時だけ出す
       probe  : Maya 側で評価する «式»。例外なく真になれば «そのツールのその機能がある»。
                バージョン番号ではなく **機能そのものの有無** で判定する
                （«実装された版以降» を番号の表を持たずに正しく判定できる）
       run    : Maya 側で実行する Python。PATH（1 件）・PATHS（全件）が使える
  2. tests/offscreen/test_dcc_tool_actions.py の EXPECT に 1 行足す
  判定は Maya につながった時に 1 回だけ（全件まとめて）聞き、Maya ごとに覚える。
"""
import json

ACTIONS = [
    {
        # mGear 4.0.0（2021-05）から。メニューの «Shifter › Build From Guide Template File»
        # と同じ関数（mgear.shifter.io.build_from_file）にファイルを渡す。
        "id": "mgear_build_from_template",
        "tool": "mGear",
        "label": ("ガイドテンプレートからビルド", "Build From Guide Template File"),
        "exts": (".sgt",),
        "single": True,
        "probe": "callable(getattr(__import__('mgear.shifter.io', fromlist=['io']), 'build_from_file', None))",
        "run": "from mgear.shifter import io as _mg_io\n_mg_io.build_from_file(filePath=PATH)\n",
    },
    {
        # mGear 4.0.0 から（2026-12-17 ユーザー指示: .sgt のインポート）
        "id": "mgear_import_template",
        "tool": "mGear",
        "label": ("ガイドテンプレートをインポート", "Import Guide Template"),
        "exts": (".sgt",),
        "single": True,
        "probe": "callable(getattr(__import__('mgear.shifter.io', fromlist=['io']), 'import_guide_template', None))",
        "run": "from mgear.shifter import io as _mg_io\n_mg_io.import_guide_template(PATH)\n",
    },
    {
        # 書き出しは «選択を保存» の形式に .sgt を足す（右クリックには出さない。exts は空）。
        # 選んでいるガイドをテンプレートとして書く（mGear の Export Guide Template と同じ関数）
        "id": "mgear_export_template",
        "tool": "mGear",
        "label": ("ガイドテンプレートを書き出し", "Export Guide Template"),
        "exts": (),
        "export_ext": ".sgt",
        "probe": "callable(getattr(__import__('mgear.shifter.io', fromlist=['io']), 'export_guide_template', None))",
        "run": ("import maya.cmds as _c\n"
                "if not (_c.ls(selection=True) or []):\n"
                "    raise RuntimeError('@@NEED_GUIDE@@')\n"
                "from mgear.shifter import io as _mg_io\n_mg_io.export_guide_template(filePath=PATH)\n"),
    },
    {
        # 2026-12-18（ユーザー報告: 新規はできるが、既存の .sgt に上書きで書き出せない）:
        # 既存の .sgt の右クリックから、選んでいるガイドをそのファイルに上書きで書き出す（確認を出す）
        "id": "mgear_export_template_overwrite",
        "tool": "mGear",
        "label": ("選択したガイドをこのファイルに書き出し（上書き）", "Export Selected Guide to This File (overwrite)"),
        "exts": (".sgt",),
        "single": True,
        "writes": True,          # 選んだファイルを書き換える（r163: チェックアウトの確認を通す）
        "confirm": ("%s を、選んでいるガイドで上書きします。よろしいですか？",
                    "Overwrite %s with the selected guide?"),
        "probe": "callable(getattr(__import__('mgear.shifter.io', fromlist=['io']), 'export_guide_template', None))",
        "run": ("import maya.cmds as _c\n"
                "if not (_c.ls(selection=True) or []):\n"
                "    raise RuntimeError('@@NEED_GUIDE@@')\n"
                "from mgear.shifter import io as _mg_io\n_mg_io.export_guide_template(filePath=PATH)\n"),
    },
]

_PROBE_SRC = """
import json
_r = {}
for _id, _ex in %r:
    try:
        _r[_id] = bool(eval(_ex, {}))
    except Exception:
        _r[_id] = False
_mfm_result = 'MFMTOOLS:' + json.dumps(_r)
"""


def probe_code(actions=None):
    """Maya へ送る «全部まとめて調べる» 単一式。"""
    acts = ACTIONS if actions is None else actions
    src = _PROBE_SRC % ([(a["id"], a["probe"]) for a in acts],)
    return "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % src


def parse_probe(reply):
    """{id: bool} か None（読めない時）。"""
    s = str(reply or "")
    i = s.find("MFMTOOLS:")
    if i < 0:
        return None
    try:
        return json.loads(s[i + len("MFMTOOLS:"):].strip().splitlines()[0])
    except Exception:
        return None


def matching(paths, available, actions=None):
    """選択（paths）と «その Maya で使える» 一覧 available（{id: bool}）から、出す項目。"""
    import os
    acts = ACTIONS if actions is None else actions
    if not paths or not available:
        return []
    exts = {os.path.splitext(p)[1].lower() for p in paths}
    out = []
    for a in acts:
        if not available.get(a["id"]):
            continue
        if a.get("single") and len(paths) != 1:
            continue
        if exts and a["exts"] and exts <= set(a["exts"]):
            out.append(a)
    return out


def export_exts(available, actions=None):
    """«選択を保存» に足す拡張子 [(拡張子, action)]（その Maya で使えるものだけ）。"""
    acts = ACTIONS if actions is None else actions
    return [(a["export_ext"], a) for a in acts if a.get("export_ext") and (available or {}).get(a["id"])]


def export_action(ext, actions=None):
    acts = ACTIONS if actions is None else actions
    for a in acts:
        if a.get("export_ext") == (ext or "").lower():
            return a
    return None


def run_code(action, paths):
    """実行する Python（commandPort へ送る単一式）。"""
    pre = "PATHS = %r\nPATH = PATHS[0] if PATHS else ''\n" % ([p.replace("\\\\", "/") for p in paths],)
    from core.i18n import tr
    body = pre + action["run"].replace(
        "'@@NEED_GUIDE@@'", repr(tr("mGear のガイドを選んでから書き出してください",
                                      "Select an mGear guide, then export again")))
    src = ("try:\n" + "".join("    " + l + "\n" for l in body.splitlines())
           + "except Exception as _e:\n"
           "    import traceback as _tb\n"
           "    _tb.print_exc()\n"
           "    _mfm_result = 'Failed: ' + str(_e)\n")
    return "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % src
