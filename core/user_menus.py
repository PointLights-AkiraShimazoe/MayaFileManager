"""右クリックの «ユーザー» メニュー（2026-12-16 ユーザー指示）。

編集 › 環境設定 で、拡張子・メニュー名・Python を登録する。選んだファイルに対して
その Python を実行する。設定（user_context_menus）は Manager 全体の設定に持ち、
設定の書き出し（チームへの配布）にも入る。

スクリプトの中で使える名前:
  PATH  … 選んだファイル（1 件目）のフルパス
  PATHS … 選んだファイル全部のフルパスの list
実行先: "maya"（接続中の Maya で実行・既定）／ "manager"（この Manager の中で実行）
"""
import os

KEY = "user_context_menus"
TARGETS = ("maya", "manager")


def normalize_exts(text):
    """".sgt, ma .MB" → [".sgt", ".ma", ".mb"]。"*" はすべて。"""
    out = []
    for t in str(text or "").replace(",", " ").replace(";", " ").split():
        t = t.strip().lower()
        if not t:
            continue
        if t != "*" and not t.startswith("."):
            t = "." + t
        if t not in out:
            out.append(t)
    return out


def load(sm):
    items = sm.get(KEY, []) if sm is not None else []
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        out.append({"name": name,
                    "exts": normalize_exts(" ".join(it.get("exts") or [])),
                    "target": it.get("target") if it.get("target") in TARGETS else "maya",
                    "script": str(it.get("script") or "")})
    return out


def save(sm, items, write=True):
    sm.set(KEY, [{"name": i["name"], "exts": list(i["exts"]), "target": i.get("target", "maya"),
                  "script": i.get("script", "")} for i in items], save=write)


def matching(items, paths):
    if not paths:
        return []
    exts = {os.path.splitext(p)[1].lower() for p in paths}
    return [i for i in items if "*" in i["exts"] or (exts and exts <= set(i["exts"]))]


def _body(item, paths):
    pre = "PATHS = %r\nPATH = PATHS[0] if PATHS else ''\n" % ([p.replace("\\\\", "/") for p in paths],)
    return pre + item.get("script", "")


def maya_code(item, paths):
    src = ("try:\n" + "".join("    " + l + "\n" for l in _body(item, paths).splitlines())
           + "except Exception as _e:\n"
           "    import traceback as _tb\n"
           "    _tb.print_exc()\n"
           "    _mfm_result = 'Failed: ' + str(_e)\n")
    return "(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % src


def run_local(item, paths):
    """Manager の中で実行。成功は None、失敗はエラー文。"""
    import traceback
    try:
        exec(compile(_body(item, paths), "<%s>" % item.get("name", "user"), "exec"), {"__name__": "__mfm_user__"})
        return None
    except Exception:
        return traceback.format_exc(limit=3)
