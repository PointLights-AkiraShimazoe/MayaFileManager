# -*- coding: utf-8 -*-
"""2026-12-17（ユーザー指摘: 他の人にチェックアウトされている表示が出ない／青チェックのはず）。

p4 -ztag fstat は他の人の一覧を «... ... otherOpen0 user@ws» と一段下げて出す
（https://ftp.perforce.com/perforce/r16.2/doc/manuals/cmdref/p4_fstat.html）。
* 右の状態・ファイル情報・保存前チェック（save_target_guard）のどれも、一段下げの行から
  使っている人を読める
* 他の人のチェックアウトのアイコンは P4V と同じ青チェック（自分の赤チェックと区別できる）"""
import os
import sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from core.integrations import p4_provider
from core.integrations.base import ST_OTHER_OPEN, ST_MODIFIED, norm
from core import save_target_guard as sg

d = os.path.join(ROOT, "tests")            # 実在するフォルダ（未追加の列挙用）
sample = "\n".join([
    "... clientFile /w/a.ma", "... headRev 2", "... haveRev 2",
    "... ... otherOpen0 carol@ws2", "... ... otherAction0 edit", "... otherOpen 1", "",
    "... clientFile /w/b.ma", "... headRev 2", "... haveRev 2", "... action edit",
    "... ... otherOpen0 dave@ws3", "... otherOpen 1", "",
])
p4_provider.run = lambda cmd, cwd=None, timeout=None: (0, sample, "")
prov = p4_provider.P4Provider()
prov.p4 = "p4"
prov.client_for = lambda dd: "ws"
prov.conn_args_for = lambda dd: []
st = prov.fetch_status("/w", d)
assert st[norm("/w/a.ma")] == ST_OTHER_OPEN, st
assert st[norm("/w/b.ma")] == ST_MODIFIED, st            # 自分のチェックアウトが先
info = prov._file_info[norm("/w/a.ma")]
assert info["others"] == ["carol@ws2"], info
print("p4 provider reads nested otherOpen lines: OK")

ns = {}
exec(sg.HELPERS_SRC, ns)
s = ns["parse_fstat"]("... depotFile //d/a.ma\n... headRev 2\n... haveRev 2\n"
                      "... ... otherOpen0 carol@ws2\n... otherOpen 1\n")
assert s["others"] == ["carol@ws2"], s
print("save guard reads nested otherOpen lines: OK")

from PySide6.QtGui import QImage
im = QImage(os.path.join(ROOT, "resources", "icons", "badge_p4_other.png"))
px = [im.pixelColor(x, y) for x in range(im.width()) for y in range(im.height())]
px = [c for c in px if c.alpha() > 128]
r = sum(c.red() for c in px) / len(px)
b = sum(c.blue() for c in px) / len(px)
assert b > r + 60, ("青チェック", r, b)
print("other-open badge is blue: OK")
print("ALL OK")
