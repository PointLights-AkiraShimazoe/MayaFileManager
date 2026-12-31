# -*- coding: utf-8 -*-
"""裏起動と、版別の連携ファイル（2026-12-28）。

実機の不具合: 共通だけが新しく、版別に古い連携が残っていると、Maya は版別の方を読むので裏の Maya が合図を
受け取れない。判定は «どちらかが新しければよい» だったため見逃し、試験は設定フォルダが空の形しか見ていなかった。
2022〜2027 の全部で、入り方の組み合わせを確かめる。書くのは試験用の一時フォルダだけ。
"""
import hashlib
import io
import os
import shutil

from _common import finish
from core import maya_bridge as mb, standby as sb
from core.log_dir import user_log_dir

fails = []
VERS = ("2022", "2023", "2024", "2025", "2026", "2027")
assert "Documents" not in mb.maya_app_dir(), "試験用の設定フォルダではない"
OLD = mb.MODULE_SNIPPET                      # v5 の中身を今の版から作る（足したのは «口» だけ）
a, b = OLD.index("    import os as _os\n    _agent"), OLD.index("except Exception:\n    pass\n", OLD.index("_held:\n"))
OLD = OLD[:a] + "    _mu.executeDeferred(_mfm_open_bridge_port)\n" + OLD[b:]
OLD = OLD.replace("mfm-snippet-version: 6", "mfm-snippet-version: 5")


from _standby_world import used_before
used_before(*VERS)


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def put(where, text):
    mb.install_bridge(where)
    if text is not None:
        with io.open(mb.bridge_module_usersetup(where), "w", encoding="ascii", newline="\n") as f:
            f.write(text)


def clean():
    for v in (None,) + VERS:
        mb.uninstall_bridge(v)
    shutil.rmtree(KEEP, ignore_errors=True)


def text(where):
    with io.open(mb.bridge_module_usersetup(where), encoding="ascii") as f:
        return f.read()


def digest(t):
    """試験ではポートの番号をずらしてあるので、本番の番号に戻して比べる。"""
    r = mb.PORT_RANGE
    t = t.replace("range(%d, %d)" % (r[0], r[-1] + 1), "range(20261, 20270)")
    return hashlib.sha256(t.encode()).hexdigest()


KEEP = os.path.join(os.path.dirname(user_log_dir()), "bridge_backup")
kept = lambda: sorted(os.listdir(KEEP)) if os.path.isdir(KEEP) else []

check(digest(OLD) in mb.KNOWN_SNIPPETS, "0.9.40 が入れた物と 1 文字も違わない古い連携を作れる")
check(digest(mb.MODULE_SNIPPET) in mb.KNOWN_SNIPPETS,
      "今の中身も «MFM の書いた物» の一覧にある（変えたら、変える前の値を残して足す）")

mb.KNOWN_SNIPPETS = mb.KNOWN_SNIPPETS | {hashlib.sha256(OLD.encode()).hexdigest()}
NEW, EDITED = None, OLD.replace("import maya.utils as _mu", "import maya.utils as _mu  # studio")
for v in VERS:
    #      名前                          共通    版別    判定      更新する数  更新の後
    for name, common, own, want, n, after in (
            ("版別が古く共通は新しい", NEW, OLD, "old", 1, ""), ("共通だけ新しい", NEW, 0, "", 0, ""),
            ("版別だけ新しい", 0, NEW, "", 0, ""), ("両方古い", OLD, OLD, "old", 2, ""),
            ("共通だけ古い", OLD, 0, "old", 1, ""), ("版別だけ古い", 0, OLD, "old", 1, ""),
            ("無い", 0, 0, "none", 1, ""), ("両方新しい", NEW, NEW, "", 0, ""),
            ("版別に人の手", NEW, EDITED, "custom", 0, "custom"), ("共通に人の手", EDITED, 0, "custom", 0, "custom"),
            ("版別は古く共通に人の手", EDITED, OLD, "old", 1, "")):
        clean()
        for where, t in ((None, common), (v, own)):
            if t != 0:
                put(where, t)
        got = sb.bridge_problem(v)
        done = sb.update_bridge(v)
        ok = got == want and len(done) == n and sb.bridge_problem(v) == after
        if EDITED in (common, own):
            ok = ok and text(None if common == EDITED else v) == EDITED
        ok = ok and len(kept()) == (n if want == "old" else 0)
        check(ok, "%s: %s → %s、更新 %d、控え %d" % (v, name, got or "使える", len(done), len(kept())))

# ほかの版の物には触らない。控えは元のまま
clean()
for w in (None,) + VERS:
    put(w, OLD)
sb.update_bridge("2024")
check([mb.module_snippet_version(w) for w in (None,) + VERS] == [6, 5, 5, 6, 5, 5, 5], "新しくするのは、共通と選んだ版だけ")
one = [d for d in kept() if d.endswith("_2024")]
with io.open(os.path.join(KEEP, one[0], "userSetup.py"), encoding="ascii") as f:
    check(f.read() == OLD and os.path.isfile(os.path.join(KEEP, one[0], mb.MODULE_NAME + ".mod")), "控えに前の 2 ファイルがある")
check(not mb.usersetup_is_outdated("2024") and mb.outdated_targets() == [], "混ざっていても «古い» とは知らせない")

# .mod を書き換えてある物も触らない
clean()
put("2025", OLD)
with io.open(mb.bridge_mod_path("2025"), "a", encoding="ascii") as f:
    f.write("scripts: extra\n")
check(sb.bridge_problem("2025") == "custom" and sb.update_bridge("2025") == [], ".mod に人の手が入っていれば触らない")
clean()
finish(not fails)
