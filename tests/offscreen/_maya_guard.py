# -*- coding: utf-8 -*-
"""試験が本物の Maya・Blender へ何も送らないための見張り（2026-12-26）。

禁止する番号の一覧ではなく、**許した相手の一覧**で決める。通すのは «許したプロセス（pid と起動時刻）が、
試験用の番号で聞いている» 時だけ。相手は OS の表で、つなぐ直前と送る直前の両方で確かめる。
それ以外が相手なら 1 バイトも送らずに止め、以後は何もつながない（stop が呼ばれる）。

以前は番号をずらすだけだった。設定に残っていた «最後につないだ番号» がそれを素通りし、試験の «開く» が
作業中の Maya へ届いた。"""
import ctypes
import json
import os
import socket
import struct
import sys

_real = {n: getattr(socket.socket, n) for n in ("connect", "connect_ex", "send", "sendall", "sendto")}
HISTORY_KEYS = ("maya_command_port", "blender_command_port", "maya_command_target", "blender_command_target")


def born(pid):
    """プロセスの起動時刻。無い・読めない時は None。"""
    if sys.platform != "win32":
        try:
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rsplit(")", 1)[1].split()[19]
        except OSError:
            return None
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    try:
        t = [ctypes.c_ulonglong() for _ in range(4)]
        ok = k.GetProcessTimes(ctypes.c_void_p(h), *[ctypes.byref(x) for x in t])
        return t[0].value if ok and not t[1].value else None
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def listeners():
    """{番号: {pid, …}}。IPv4 と IPv6 の両方。読めない時は None（＝何も通さない）。"""
    if sys.platform != "win32":
        return None
    out = {}
    fn = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    for family, row, p_at, pid_at in ((2, 24, 8, 20), (23, 56, 20, 52)):
        size = ctypes.c_ulong(0)
        for _ in range(5):                       # 読む間に表が伸びることがある
            buf = ctypes.create_string_buffer(size.value + 4096)
            size.value = len(buf)
            rc = fn(buf, ctypes.byref(size), False, family, 3, 0)
            if rc == 0:
                break
        if rc != 0:
            return None
        for i in range(struct.unpack_from("<I", buf, 0)[0]):
            at = 4 + i * row
            port = struct.unpack_from("!H", buf, at + p_at)[0]
            out.setdefault(port, set()).add(struct.unpack_from("<I", buf, at + pid_at)[0])
    return out


class Guard:
    def __init__(self, ports, stop=None):
        """ports: 試験用の番号。stop(理由): 許していない相手だった時に 1 回呼ぶ。"""
        self.ports, self.stop, self.pids = set(ports), stop, {}
        self.stopped, self.log = "", []

    def allow(self, pid):
        """自分が起動したプロセスを許す。"""
        t = born(pid)
        if t is None:
            raise ValueError("起動時刻が読めない pid %s は許せない" % pid)
        self.pids[int(pid)] = t

    def judge(self, port):
        """(通すか, 理由)。つながずに決める。理由が "" の «通さない» は、誰も聞いていないだけ。"""
        who = listeners()
        if who is None:
            return False, "相手を確かめられない（番号 %s）" % port
        who = who.get(int(port), set())
        if not who:
            return False, ""
        bad = sorted(p for p in who if p not in self.pids or born(p) != self.pids[p])
        if bad:
            return False, "許していない相手（番号 %s / pid %s）" % (port, bad)
        if int(port) not in self.ports and who != {os.getpid()}:
            return False, "試験用でない番号 %s" % port
        return True, ""

    def check(self, address):
        if self.stopped:
            raise ConnectionRefusedError("試験は止めてある: " + self.stopped)
        if not (isinstance(address, tuple) and address[0] in ("127.0.0.1", "localhost", "::1")):
            ok, why = False, "この PC の外 %r" % (address,)
        else:
            ok, why = self.judge(address[1])
        if why:
            self.stopped = why
            self.log.append(why)
            print("MAYA-GUARD 送らずに止めた: " + why, flush=True)
            if self.stop:
                self.stop(why)
        if not ok:
            raise ConnectionRefusedError(why or "誰も聞いていない")

    def install(self):
        def connect(s, address):
            self.check(address)
            return _real["connect"](s, address)

        def connect_ex(s, address):
            try:
                self.check(address)
            except ConnectionRefusedError:
                return 10061
            return _real["connect_ex"](s, address)

        def before_send(name):
            def f(s, *a):
                try:
                    me, peer = s.getsockname(), s.getpeername()
                except OSError:
                    me = peer = None
                # 自分が受けた側の接続（返事）は、聞いている番号が «こちら側» になる
                if isinstance(peer, tuple) and not self._accepted(me):
                    self.check(peer)
                return _real[name](s, *a)
            return f

        def sendto(s, *a):
            self.check(a[-1])
            return _real["sendto"](s, *a)
        socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
        socket.socket.send, socket.socket.sendall = before_send("send"), before_send("sendall")
        socket.socket.sendto = sendto
        return self

    def _accepted(self, me):
        return isinstance(me, tuple) and os.getpid() in (listeners() or {}).get(me[1], ())

    @staticmethod
    def uninstall():
        for n, f in _real.items():
            setattr(socket.socket, n, f)


def empty_settings(folder):
    """試験用の設定の置き場を空で作る。普段の設定は写さない（接続先・履歴・最近の一覧が付いてくる）。"""
    os.makedirs(folder)                          # 既にあれば失敗させる
    return folder


def leftovers(folder):
    """置き場に残っている接続先の番号（空のはず）。"""
    out = []
    for base, _d, names in os.walk(folder):
        for n in names:
            if n.endswith(".json"):
                with open(os.path.join(base, n), encoding="utf-8") as f:
                    d = json.load(f)
                out += [(n, k, d[k]) for k in HISTORY_KEYS if isinstance(d, dict) and d.get(k)]
    return out
