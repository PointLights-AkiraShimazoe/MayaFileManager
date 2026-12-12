"""Windows のエクスプローラーの書庫機能（シェル）で書庫を読む（r163）。

tar.exe（libarchive）は、書庫の中の名前を Windows の ANSI コードページ
（日本語の PC なら Shift_JIS 相当）に直してから扱うので、そこに無い字
（中国語の漢字 «桦» など）の名前は «empty or unreadable filename ... skipping»
で飛ばされ、一覧も展開もできない（ユーザー報告 2026-12-13 の .rar）。
エクスプローラー（Windows 11 は .rar / .7z なども開ける）は名前を Unicode の
まま扱えるので、tar.exe で読めない時だけこちらで一覧と展開をする。

ctypes だけで書く（追加の配布物を増やさない）。UI スレッドから呼ばれても
重くならない程度の処理（一覧は数百件まで）。
"""
import ctypes
import os

_OK = os.name == "nt"
if _OK:
    from ctypes import wintypes as _wt

    class _GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]

    class _PROPKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", _wt.DWORD)]

    _ole32 = ctypes.OleDLL("ole32")
    _shell32 = ctypes.OleDLL("shell32")
    _HR = ctypes.c_long

    def _guid(s):
        g = _GUID()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p("{%s}" % s), ctypes.byref(g))
        return g

    IID_IShellItem = _guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")
    IID_IShellItem2 = _guid("7e9fb0d3-919f-4307-ab2e-9b1860310c93")
    IID_IEnumShellItems = _guid("70629033-e363-4a28-a567-0db78006e6d7")
    BHID_EnumItems = _guid("94f60519-2850-4924-aa5a-d15e84868039")
    CLSID_FileOperation = _guid("3ad05575-8857-4850-9277-11b85bdb8e09")
    IID_IFileOperation = _guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
    PKEY_Size = _PROPKEY(_guid("b725f130-47ef-101a-a5f1-02608c9eebac"), 12)
    SIGDN_PARENTRELATIVEPARSING = 0x80018001
    SFGAO_FOLDER = 0x20000000
    SFGAO_STREAM = 0x00400000


def _m(ptr, idx, *argtypes, raw=False):
    """COM のメソッド（vtable の idx 番目）。失敗（HRESULT < 0）は OSError。"""
    vt = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    fn = ctypes.WINFUNCTYPE(_HR, ctypes.c_void_p, *argtypes)(vt[idx])
    if raw:
        return fn

    def call(*a):
        hr = fn(*a)
        if hr < 0:
            raise OSError("HRESULT 0x%08X" % (hr & 0xFFFFFFFF))
        return hr
    return call


def _release(ptr):
    if ptr:
        try:
            vt = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(ptr)
        except Exception:
            pass


def _co_init():
    try:
        _ole32.CoInitializeEx(None, 0x2)
    except OSError:
        pass          # 既に別の形で初期化済み


def _item_from_path(path):
    out = ctypes.c_void_p()
    _shell32.SHCreateItemFromParsingName(ctypes.c_wchar_p(path), None,
                                         ctypes.byref(IID_IShellItem), ctypes.byref(out))
    return out.value


def _child(parent, name):
    out = ctypes.c_void_p()
    _shell32.SHCreateItemFromRelativeName(ctypes.c_void_p(parent), ctypes.c_wchar_p(name), None,
                                          ctypes.byref(IID_IShellItem), ctypes.byref(out))
    return out.value


def _name(item):
    p = ctypes.c_void_p()
    _m(item, 5, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(item, SIGDN_PARENTRELATIVEPARSING, ctypes.byref(p))
    try:
        return ctypes.wstring_at(p.value)
    finally:
        _ole32.CoTaskMemFree(p)


def _attrs(item):
    a = ctypes.c_uint32()
    _m(item, 6, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32))(item, SFGAO_FOLDER | SFGAO_STREAM, ctypes.byref(a))
    return a.value


def _size(item):
    i2 = ctypes.c_void_p()
    try:
        _m(item, 0, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(item, ctypes.byref(IID_IShellItem2), ctypes.byref(i2))
        v = ctypes.c_ulonglong()
        _m(i2.value, 19, ctypes.POINTER(_PROPKEY), ctypes.POINTER(ctypes.c_ulonglong))(i2.value, ctypes.byref(PKEY_Size), ctypes.byref(v))
        return int(v.value)
    except OSError:
        return 0
    finally:
        _release(i2.value)


def _children(item):
    en = ctypes.c_void_p()
    _m(item, 3, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
        item, None, ctypes.byref(BHID_EnumItems), ctypes.byref(IID_IEnumShellItems), ctypes.byref(en))
    try:
        nxt = _m(en.value, 3, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_ulong), raw=True)
        while True:
            it = ctypes.c_void_p(); got = ctypes.c_ulong()
            hr = nxt(en.value, 1, ctypes.byref(it), ctypes.byref(got))
            if hr != 0 or not got.value:
                break
            yield it.value
    finally:
        _release(en.value)


def list_archive(path, limit=5000):
    """[(書庫内パス（フォルダは末尾 /）, フォルダか, サイズ)]。読めなければ OSError。"""
    if not _OK:
        raise OSError("not windows")
    _co_init()
    root = _item_from_path(os.path.abspath(path))
    out = []

    def walk(item, prefix, depth):
        for ch in _children(item):
            try:
                if len(out) >= limit:
                    return
                n = _name(ch)
                is_dir = bool(_attrs(ch) & SFGAO_FOLDER) and not (_attrs(ch) & SFGAO_STREAM)
                rel = prefix + n
                if is_dir:
                    out.append((rel + "/", True, 0))
                    if depth < 32:
                        walk(ch, rel + "/", depth + 1)
                else:
                    out.append((rel, False, _size(ch)))
            finally:
                _release(ch)
    try:
        walk(root, "", 0)
    finally:
        _release(root)
    return out


def extract(path, names, dest):
    """names（書庫内パス。空なら全部）を dest へ写す。dest は作っておく。"""
    if not _OK:
        raise OSError("not windows")
    _co_init()
    os.makedirs(dest, exist_ok=True)
    root = _item_from_path(os.path.abspath(path))
    held = [root]
    op = ctypes.c_void_p()
    try:
        _ole32.CoCreateInstance(ctypes.byref(CLSID_FileOperation), None, 1,
                                ctypes.byref(IID_IFileOperation), ctypes.byref(op))
        _m(op.value, 5, ctypes.c_uint32)(op.value, 0x0614)    # 無言・確認なし・エラー UI なし
        targets = []
        if not names:
            targets = [(ch, "") for ch in _children(root)]
            held += [t[0] for t in targets]
        else:
            for n in names:
                parts = [p for p in n.strip("/").split("/") if p]
                cur, sub = root, []
                for p in parts:
                    nxt = _child(cur, p)
                    held.append(nxt)
                    cur = nxt
                    sub.append(p)
                d = os.path.join(dest, *sub[:-1]) if len(sub) > 1 else dest
                os.makedirs(d, exist_ok=True)
                targets.append((cur, d))
        for it, d in targets:
            dst = _item_from_path(d or dest)
            held.append(dst)
            _m(op.value, 16, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p)(op.value, it, dst, None, None)
        _m(op.value, 21)(op.value)
    finally:
        _release(op.value)
        for h in held:
            _release(h)
