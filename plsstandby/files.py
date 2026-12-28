# -*- coding: utf-8 -*-
"""読み書きと、「準備した後に変わった物があるか」の判定。"""
import hashlib
import json
import os


def write_json(path, data):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def mark(kind, path):
    """kind: s = 更新時刻と大きさ、h = 中身、d = フォルダの中の名前。無い物も「無い」という印にする。"""
    try:
        if kind == "d":
            return hashlib.md5("\n".join(sorted(os.listdir(path))).encode("utf-8", "replace")).hexdigest()
        if kind == "h":
            with open(path, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        s = os.stat(path)
        return "%d:%d" % (s.st_mtime_ns, s.st_size)
    except OSError:
        return "-"


def changed(marks):
    """marks = [[種類, パス, 印], ...]。変わったパスを返す。"""
    return [p for k, p, m in marks or [] if mark(k, p) != m]
