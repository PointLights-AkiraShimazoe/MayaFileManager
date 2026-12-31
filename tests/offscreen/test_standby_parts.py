# -*- coding: utf-8 -*-
"""裏起動の部品どうしのつなぎ（2026-12-26）: 渡すコード、起動の引数、連携の口、EXE の中身、終了。"""
import io
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from unittest import mock

from _common import ROOT, finish, tmpdir

from core import child_launch, maya_bridge as mb, maya_version as mv, standby as sb
from core.dcc_log import wrap_maya

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


# 1) 渡すコード: どんなパスでも壊れず、結果がファイルに残る
import builtins  # noqa: E402
work = tmpdir()
got = builtins._mfm_got = []
paths = ["C:/作業 フォルダ/A & B/it's 「引用」.ma", 'D:/a"b/%PATH%/100%/x.ma', "//srv/共有/る\\n.ma", "C:/絵文字🎨/^(1)!.ma"]
for i, p in enumerate(paths):
    out = os.path.join(work, "結果 %d.json" % i)
    inner = "import builtins\nbuiltins._mfm_got.append(%r)\n_mfm_result = %r\n" % (p, "結果:" + p)
    code = wrap_maya("(lambda _ns: (exec(%r, _ns), _ns.get('_mfm_result'))[1])({})" % inner, "開く", p, op_id="t%d" % i)
    req = json.loads(json.dumps({"python": sb.request_code(code, out)}))["python"]
    exec(compile(req, "<req>", "exec"), {"__name__": "x"})
    check(got[-1] == p and sb.take_result(out) == "結果:" + p and not os.path.exists(out), "そのまま届く %s" % ascii(p))
check(len(got) == len(paths), "実行は 1 回ずつ")

# 2) 条件: どれか 1 つでも違えば別物
inst = mv.MayaInstallation("2027", Path(work))
inst.executable = Path(work) / "maya.exe"
base = sb.make_spec(inst, ["-a"], {"X": "1"}, "")["key"]
others = [sb.make_spec(inst, ["-b"], {"X": "1"}, "")["key"], sb.make_spec(inst, ["-a"], {"X": "2"}, "")["key"],
          sb.make_spec(inst, ["-a"], {"X": "1"}, "w.bat")["key"]]
inst2 = mv.MayaInstallation("2027", Path(work))
inst2.executable = Path(work) / "other.exe"
others.append(sb.make_spec(inst2, ["-a"], {"X": "1"}, "")["key"])
check(base == sb.make_spec(inst, ["-a"], {"X": "1"}, "")["key"] and all(o != base for o in others),
      "版・exe・引数・環境・ラッパーが条件に入る")

# 3) 起動: 共通の入口（DLL の置き場を引き継がない）を通り、環境とフラグを足す
calls = []


def fake_popen(args, **kw):
    calls.append((args, kw))
    return types.SimpleNamespace(pid=1)


io.open(str(inst.executable), "w").close()
bat = os.path.join(work, "起動 & 用.bat")
io.open(bat, "w").close()
with mock.patch.object(child_launch, "popen", fake_popen):
    for wrapper in ("", bat):
        spec = sb.make_spec(inst, ["-a"], {"X": "1"}, wrapper)
        spec["launch"]({"PLSSTANDBY_ID": "z"}, 0x4000, True)
        args, kw = calls[-1]
        txt = args if isinstance(args, str) else " ".join(map(str, args))
        fl = kw["creationflags"]
        check(fl & 0x4000 and fl & subprocess.CREATE_NEW_PROCESS_GROUP, "フラグは足し合わせる（%s）" % (wrapper and "bat"))
        si = kw.get("startupinfo")
        check(bool(si) and si.wShowWindow == 0 and si.dwFlags & subprocess.STARTF_USESHOWWINDOW, "最初の窓を出さない")
        check(kw["env"].get("X") == "1" and kw["env"].get("PLSSTANDBY_ID") == "z", "環境を足す")
        check("commandPort" not in txt and "-a" in txt, "待機中はポートを開かない: %s" % ascii(txt))
        check(spec["indirect"] == bool(wrapper), "ラッパー経由かどうか")
    n = len(calls)
    mv.launch_maya(inst, command_port=20261)
    check(not calls[n][1].get("startupinfo") and not calls[n][1]["creationflags"] & 0x4000
          and "PLSSTANDBY_ID" not in calls[n][1]["env"], "普段の起動は変わらない")

# 3b) 起動画面を出さない引数: 入り切りでき、裏起動の時だけ付く。条件（key）は変えない
with mock.patch.object(child_launch, "popen", fake_popen):
    def sent(hidden, args=("-a",)):
        sb.make_spec(inst, list(args), {}, "")["launch"]({"PLSSTANDBY_ID": "z"}, 0, hidden)
        return list(calls[-1][0]).count("-nosplash")
    was, plain = (sb.NOSPLASH, sb.LOCK_FRONT), sb.make_spec(inst, ["-a"], {}, "")["key"]
    try:
        sb.NOSPLASH = sb.LOCK_FRONT = False
        check(sent(True) == 0 and not sb.make_spec(inst, [], {}, "")["lock_front"], "切なら付けない")
        sb.NOSPLASH = sb.LOCK_FRONT = True
        check(sent(True) == 1 and sent(True, ["-nosplash"]) == 1, "入なら裏起動に 1 つだけ付く")
        check(sent(False) == 0, "普通の起動には付けない")
        check(sb.make_spec(inst, [], {}, "")["front_mode"] == sb.FRONT_MODE, "前面の扱い方も渡る")
        check(sb.make_spec(inst, [], {}, "")["lock_front"] and sb.make_spec(inst, ["-a"], {}, "")["key"] == plain, "固定も渡り、条件は同じ")
        mv.launch_maya(inst)
        check("-nosplash" not in calls[-1][0], "普通の起動の関数にも付かない")
    finally:
        sb.NOSPLASH, sb.LOCK_FRONT = was

# 4) 連携の口
app = os.environ["MAYA_APP_DIR"]
check(sb.bridge_problem("2027") == "none", "無ければ «連携が要る»")
sb.update_bridge("2027")
check(sb.bridge_problem("2027") == "first", "まだ使っていない版は待たせない")
for sub in ("ja_JP", ""):                           # 日本語の Maya は ja_JP の下
    d = os.path.join(app, "2027", sub, "prefs")
    os.makedirs(d)
    check(sb.bridge_problem("2027") == "first", "設定のフォルダだけでは、まだ")
    open(os.path.join(d, "userPrefs.mel"), "w").close()
    check(sb.bridge_problem("2027") == "", "設定ができれば使える（%s）" % (sub or "英語"))
    os.remove(os.path.join(d, "userPrefs.mel"))
from _standby_world import used_before
used_before("2027")
check(sb.bridge_problem("2027") == "", "更新すれば使える")
check(sb.bridge_problem("2027", {"maya_app_dir": work}) == "appdir", "別の設定フォルダは使えない")
check(sb.bridge_problem("2027", {"MAYA_APP_DIR": app}) == "", "同じ設定フォルダなら使える")
us = mb.bridge_module_usersetup()
txt = io.open(us, encoding="ascii").read()
with io.open(us, "w", encoding="ascii", newline="\n") as f:
    f.write(txt.replace("mfm-snippet-version: 6", "mfm-snippet-version: 5"))
check(sb.bridge_problem("2027") == "custom" and not mb.usersetup_is_outdated() and mb.outdated_targets() == [],
      "前の版の連携は、裏起動の時だけ更新を聞き、普段は «古い» と言わない")

ran = []
cmds = types.ModuleType("maya.cmds")
cmds.commandPort = lambda *a, **k: False if k.get("q") else ran.append("port")
utils = types.ModuleType("maya.utils")
utils.executeDeferred = lambda fn: (ran.append("deferred"), fn())
maya = types.ModuleType("maya")
maya.cmds, maya.utils = cmds, utils
agent = os.path.join(work, "agent 仮.py")
with io.open(agent, "w", encoding="utf-8") as f:
    f.write("import builtins\nSHOW=[]\ndef on_show(fn):\n    builtins._mfm_show = fn\n")
bad = os.path.join(work, "bad.py")
with io.open(bad, "w") as f:
    f.write("raise RuntimeError('x')\n")
with mock.patch.dict(sys.modules, {"maya": maya, "maya.cmds": cmds, "maya.utils": utils}):
    def setup(env):
        del ran[:]
        with mock.patch.dict(os.environ, env):
            exec(compile(mb.MODULE_SNIPPET, "userSetup.py", "exec"), {"__name__": "x"})
        return list(ran)
    os.environ.pop("PLSSTANDBY_AGENT", None)
    check(setup({}) == ["deferred", "port"], "普段の起動は今までどおりポートを開く")
    check(setup({"PLSSTANDBY_AGENT": agent}) == [], "待機中は開かない")
    builtins._mfm_show()
    check(ran == ["port"], "前に出た時に開く")
    check(setup({"PLSSTANDBY_AGENT": bad}) == ["deferred", "port"], "口が壊れていれば普段どおり")

# 5) EXE に agent.py を «そのままのファイル» で入れる
spec = io.open(os.path.join(ROOT, "MayaFileManager.spec"), encoding="utf-8").read()
check("'plsstandby' / 'agent.py'), 'plsstandby')" in spec and "'plsstandby.host'" in spec, "ビルドの設定")
import plsstandby  # noqa: E402
check(os.path.isfile(os.path.join(os.path.dirname(plsstandby.__file__), "agent.py")), "部品がある（%s）" % plsstandby.__version__)

# 6) アプリの終わりに必ず閉じる
main = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
check("finally:\n            standby.close()" in main, "終了で閉じる")
closed = []
sb._host = types.SimpleNamespace(close=lambda: closed.append(1))
sb.close()
sb.close()
check(closed == [1], "閉じるのは 1 回")
finish(not fails)
