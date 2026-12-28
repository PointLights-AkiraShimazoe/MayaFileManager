# -*- coding: utf-8 -*-
"""偽の受け口（別プロセス）。人が使っている Maya に見立て、つながった事と届いた中身を全て記録する。

python _fake_maya.py <番号> <記録先> [シーン名]
同じ約束で話すので、Blender の役にも使う。"""
import os
import socket
import sys
import time

port, log, scene = int(sys.argv[1]), sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "work.ma")


def note(text):
    with open(log, "a", encoding="utf-8") as f:
        f.write(text.replace("\n", " ") + "\n")


s = socket.socket()
s.bind(("127.0.0.1", port))
if len(sys.argv) > 3:                    # 見張りに許されるまで聞き始めない（先に見つかると、許していない相手になる）
    note("READY %d" % os.getpid())
    while not os.path.exists(log + ".go"):
        time.sleep(0.02)
    s.listen(16)
else:
    s.listen(16)
    note("READY %d" % os.getpid())
while True:
    c, _a = s.accept()
    note("CONNECT")
    c.settimeout(3)
    try:
        data = c.recv(1 << 20).decode("utf-8", "replace")
        if data:
            note("DATA " + data)
            c.sendall(("MFMID<2027><%s><%d>MFMID\n\x00" % (scene, os.getpid())).encode()
                      if "MFMID" in data else b"ok\n\x00")
    except OSError:
        pass
    c.close()
