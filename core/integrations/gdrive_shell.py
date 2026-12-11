# -*- coding: utf-8 -*-
"""Google ドライブ（パソコン版ドライブ）の右クリック項目を、純正の右クリック拡張から
そのまま取り出して実行する（2026-12-11、ユーザー指示「アイコンや文言は純正と合わせて」）。

パソコン版ドライブは Windows のクラウドファイル属性を使わないので、«オフラインで使用
可能にする» 等を外から切り替える手段は、エクスプローラーと同じ右クリック拡張
（IContextMenu）を呼ぶことしかない。拡張を直接読み込み、その項目（文言・チェック・
サブメニュー）を一覧にし、選ばれた項目を拡張に実行させる。文言は拡張自身が返すので、
言語・版が変わっても純正と一致する。

    session = open_menu([path], hwnd)      # 取れなければ None
    session.items                           # [MenuItem, ...]（子は .children）
    session.invoke(item)                    # 拡張に実行させる
    session.close()

- 拡張はレジストリの右クリック拡張の登録から、DLL の場所が «Drive File Stream» の
  ものを探す（CLSID を決め打ちしない）。
- COM は呼んだスレッド（UI スレッド、STA）で作り・使い・解放する。
- Windows 以外・拡張が無い・失敗した時は None（呼び出し側は従来の項目に戻す）。
"""
import ctypes
import os
import sys

_IS_WIN = os.name == "nt"


def _log(msg):
    try:
        from core.integrations.manager import _ilog
        _ilog("gdrive_shell: " + msg)
    except Exception:
        pass


class MenuItem(object):
    __slots__ = ("text", "cmd", "checked", "enabled", "separator", "children", "image", "raw")

    def __init__(self, text="", cmd=-1, checked=False, enabled=True,
                 separator=False, children=None, image=None):
        self.text = text
        self.cmd = cmd                  # QueryContextMenu の idCmdFirst からのずれ
        self.checked = checked
        self.enabled = enabled
        self.separator = separator
        self.children = children or []
        self.image = image              # 拡張のアイコン (幅, 高さ, BGRA の bytes)。無ければ None
        self.raw = None                 # 調べ用（fType, hbmpItem, hbmpUnchecked, hbmpChecked）

    def __repr__(self):
        return "MenuItem(%r, cmd=%d, checked=%r, children=%d)" % (
            self.text, self.cmd, self.checked, len(self.children))


# ── 拡張の場所（CLSID）──────────────────────────────────────────────
_HANDLER_PARENTS = ("*", "AllFilesystemObjects", "Directory", "Folder", "Drive")
_DLL_MARK = "drive file stream"
_clsid_cache = []


def find_handler_clsids():
    """右クリック拡張の登録から、パソコン版ドライブの拡張の CLSID を返す（重複なし）。"""
    if not _IS_WIN:
        return []
    if _clsid_cache:
        return list(_clsid_cache[0])
    import winreg
    found = []
    for parent in _HANDLER_PARENTS:
        try:
            k = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                               parent + r"\shellex\ContextMenuHandlers")
        except OSError:
            continue
        with k:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                clsid = name if name.startswith("{") else ""
                if not clsid:
                    try:
                        with winreg.OpenKey(k, name) as sk:
                            clsid = str(winreg.QueryValueEx(sk, "")[0] or "")
                    except OSError:
                        clsid = ""
                if not clsid.startswith("{") or clsid.upper() in (c.upper() for c in found):
                    continue
                dll = ""
                for view in (0, getattr(winreg, "KEY_WOW64_64KEY", 0)):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                                            "CLSID\\%s\\InprocServer32" % clsid, 0,
                                            winreg.KEY_READ | view) as ck:
                            dll = str(winreg.QueryValueEx(ck, "")[0] or "")
                    except OSError:
                        dll = ""
                    if dll:
                        break
                if _DLL_MARK in dll.lower():
                    found.append(clsid)
    _clsid_cache.append(list(found))
    _log("拡張 %s" % (found or "なし"))
    return list(found)


# ── COM の最小限（ctypes）──────────────────────────────────────────
if _IS_WIN:
    from ctypes import wintypes as _wt

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", _wt.DWORD), ("Data2", _wt.WORD), ("Data3", _wt.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class _MENUITEMINFOW(ctypes.Structure):
        _fields_ = [("cbSize", _wt.UINT), ("fMask", _wt.UINT), ("fType", _wt.UINT),
                    ("fState", _wt.UINT), ("wID", _wt.UINT), ("hSubMenu", _wt.HMENU),
                    ("hbmpChecked", _wt.HBITMAP), ("hbmpUnchecked", _wt.HBITMAP),
                    ("dwItemData", ctypes.c_size_t), ("dwTypeData", _wt.LPWSTR),
                    ("cch", _wt.UINT), ("hbmpItem", _wt.HBITMAP)]

    class _CMINVOKECOMMANDINFO(ctypes.Structure):
        _fields_ = [("cbSize", _wt.DWORD), ("fMask", _wt.DWORD), ("hwnd", _wt.HWND),
                    ("lpVerb", ctypes.c_void_p), ("lpParameters", ctypes.c_char_p),
                    ("lpDirectory", ctypes.c_char_p), ("nShow", ctypes.c_int),
                    ("dwHotKey", _wt.DWORD), ("hIcon", _wt.HANDLE)]

    _ole32 = ctypes.WinDLL("ole32")
    _shell32 = ctypes.WinDLL("shell32")
    _user32 = ctypes.WinDLL("user32")

    _ole32.CLSIDFromString.argtypes = [_wt.LPCWSTR, ctypes.POINTER(_GUID)]
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, _wt.DWORD]
    _ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, _wt.DWORD,
                                        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    _shell32.SHParseDisplayName.argtypes = [_wt.LPCWSTR, ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_void_p), _wt.ULONG,
                                            ctypes.POINTER(_wt.ULONG)]
    _shell32.SHBindToParent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID),
                                        ctypes.POINTER(ctypes.c_void_p),
                                        ctypes.POINTER(ctypes.c_void_p)]
    _shell32.ILClone.argtypes = [ctypes.c_void_p]
    _shell32.ILClone.restype = ctypes.c_void_p
    _shell32.ILRemoveLastID.argtypes = [ctypes.c_void_p]
    _shell32.ILFree.argtypes = [ctypes.c_void_p]
    _user32.CreatePopupMenu.restype = _wt.HMENU
    _user32.DestroyMenu.argtypes = [_wt.HMENU]
    _user32.GetMenuItemCount.argtypes = [_wt.HMENU]
    _user32.GetMenuItemInfoW.argtypes = [_wt.HMENU, _wt.UINT, _wt.BOOL,
                                         ctypes.POINTER(_MENUITEMINFOW)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [("bmType", _wt.LONG), ("bmWidth", _wt.LONG), ("bmHeight", _wt.LONG),
                    ("bmWidthBytes", _wt.LONG), ("bmPlanes", _wt.WORD),
                    ("bmBitsPixel", _wt.WORD), ("bmBits", ctypes.c_void_p)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", _wt.DWORD), ("biWidth", _wt.LONG), ("biHeight", _wt.LONG),
                    ("biPlanes", _wt.WORD), ("biBitCount", _wt.WORD),
                    ("biCompression", _wt.DWORD), ("biSizeImage", _wt.DWORD),
                    ("biXPelsPerMeter", _wt.LONG), ("biYPelsPerMeter", _wt.LONG),
                    ("biClrUsed", _wt.DWORD), ("biClrImportant", _wt.DWORD)]

    _gdi32 = ctypes.WinDLL("gdi32")
    _gdi32.GetObjectW.argtypes = [_wt.HANDLE, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetDIBits.argtypes = [_wt.HDC, _wt.HBITMAP, _wt.UINT, _wt.UINT, ctypes.c_void_p,
                                 ctypes.c_void_p, _wt.UINT]
    _user32.GetDC.argtypes = [_wt.HWND]
    _user32.GetDC.restype = _wt.HDC
    _user32.ReleaseDC.argtypes = [_wt.HWND, _wt.HDC]

    _HRESULT = ctypes.c_long

    def _guid(s):
        g = _GUID()
        if _ole32.CLSIDFromString(s, ctypes.byref(g)) != 0:
            raise OSError("bad guid " + s)
        return g

    _IID_IShellFolder = _guid("{000214E6-0000-0000-C000-000000000046}")
    _IID_IDataObject = _guid("{0000010E-0000-0000-C000-000000000046}")
    _IID_IShellExtInit = _guid("{000214E8-0000-0000-C000-000000000046}")
    _IID_IContextMenu = _guid("{000214E4-0000-0000-C000-000000000046}")
    _IID_IContextMenu2 = _guid("{000214F4-0000-0000-C000-000000000046}")
    _IID_IContextMenu3 = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")

    def _method(ptr, index, restype, *argtypes):
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return proto(vtbl[index])

    def _release(ptr):
        if ptr:
            try:
                _method(ptr, 2, _wt.ULONG)(ptr)
            except Exception:
                pass

    def _qi(ptr, iid):
        out = ctypes.c_void_p()
        hr = _method(ptr, 0, _HRESULT, ctypes.POINTER(_GUID),
                     ctypes.POINTER(ctypes.c_void_p))(ptr, ctypes.byref(iid), ctypes.byref(out))
        return out.value if hr == 0 else None

_ID_FIRST = 1
_ID_LAST = 0x7FFF
_WM_INITMENUPOPUP = 0x0117


class ShellMenuSession(object):
    """拡張 1 つ分の右クリック項目。close() するまで拡張を保持する。"""

    def __init__(self, cm, hmenu, hwnd, items):
        self._cm = cm
        self._hmenu = hmenu
        self._hwnd = hwnd
        self.items = items

    def invoke(self, item):
        if not self._cm or item is None or item.cmd < 0:
            return False
        info = _CMINVOKECOMMANDINFO()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0
        info.hwnd = self._hwnd or None
        info.lpVerb = item.cmd                 # MAKEINTRESOURCE(ずれ)
        info.nShow = 1                         # SW_SHOWNORMAL
        hr = _method(self._cm, 4, _HRESULT, ctypes.POINTER(_CMINVOKECOMMANDINFO))(
            self._cm, ctypes.byref(info))
        _log("実行 %r hr=0x%08X" % (item.text, hr & 0xFFFFFFFF))
        return hr == 0

    def close(self):
        if self._hmenu:
            try:
                _user32.DestroyMenu(self._hmenu)
            except Exception:
                pass
            self._hmenu = None
        if self._cm:
            _release(self._cm)
            self._cm = None


def _bitmap_bytes(hbmp):
    """メニュー項目のビットマップを (幅, 高さ, BGRA) に写す。使えない物は None。"""
    v = hbmp or 0
    bits = 8 * ctypes.sizeof(ctypes.c_void_p)
    sv = v - (1 << bits) if v >= (1 << (bits - 1)) else v   # GDI のハンドルは符号拡張で来る
    if -1 <= sv <= 11:
        return None                                  # 無し・HBMMENU_* の決まった値
    bm = _BITMAP()
    if not _gdi32.GetObjectW(v, ctypes.sizeof(bm), ctypes.byref(bm)):
        return None
    w, h = bm.bmWidth, abs(bm.bmHeight)
    if not (0 < w <= 256 and 0 < h <= 256):
        return None
    bih = _BITMAPINFOHEADER()
    bih.biSize = ctypes.sizeof(bih)
    bih.biWidth = w
    bih.biHeight = -h                                # 上から下へ
    bih.biPlanes = 1
    bih.biBitCount = 32
    bih.biCompression = 0                            # BI_RGB
    buf = ctypes.create_string_buffer(w * h * 4)
    hdc = _user32.GetDC(None)
    try:
        n = _gdi32.GetDIBits(hdc, v, 0, h, buf, ctypes.byref(bih), 0)
    finally:
        _user32.ReleaseDC(None, hdc)
    if n != h:
        return None
    data = bytearray(buf.raw)
    if bm.bmBitsPixel < 32 or not any(data[3::4]):
        data[3::4] = b"\xff" * (w * h)               # 透明度の無い絵は不透明に
    return (w, h, bytes(data))


def _read_menu(hmenu, cm2, cm3, depth=0):
    items = []
    n = _user32.GetMenuItemCount(hmenu)
    for i in range(max(0, n)):
        mii = _MENUITEMINFOW()
        mii.cbSize = ctypes.sizeof(mii)
        # STATE ID SUBMENU CHECKMARKS STRING BITMAP FTYPE
        mii.fMask = 0x1 | 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100
        if not _user32.GetMenuItemInfoW(hmenu, i, True, ctypes.byref(mii)):
            continue
        if mii.fType & 0x800:                          # MFT_SEPARATOR
            items.append(MenuItem(separator=True))
            continue
        text = ""
        if mii.cch:
            buf = ctypes.create_unicode_buffer(mii.cch + 1)
            mii2 = _MENUITEMINFOW()
            mii2.cbSize = ctypes.sizeof(mii2)
            mii2.fMask = 0x40
            mii2.dwTypeData = ctypes.cast(buf, _wt.LPWSTR)
            mii2.cch = mii.cch + 1
            if _user32.GetMenuItemInfoW(hmenu, i, True, ctypes.byref(mii2)):
                text = buf.value
        children = []
        if mii.hSubMenu and depth < 3:
            # 拡張によってはサブメニューを開く時に中身を作る
            lparam = i
            for cmx, idx in ((cm3, 7), (cm2, 6)):
                if not cmx:
                    continue
                try:
                    if idx == 7:
                        res = ctypes.c_ssize_t()
                        _method(cmx, 7, _HRESULT, _wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
                                ctypes.POINTER(ctypes.c_ssize_t))(
                            cmx, _WM_INITMENUPOPUP, mii.hSubMenu, lparam, ctypes.byref(res))
                    else:
                        _method(cmx, 6, _HRESULT, _wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t)(
                            cmx, _WM_INITMENUPOPUP, mii.hSubMenu, lparam)
                    break
                except Exception:
                    continue
            children = _read_menu(mii.hSubMenu, cm2, cm3, depth + 1)
        if not text and not children:
            continue                                    # 自前描画で文言が取れない項目
        # 絵は hbmpItem か、古い作りの拡張は SetMenuItemBitmaps の «未チェックの絵»
        image = _safe_bitmap(mii.hbmpItem) or _safe_bitmap(mii.hbmpUnchecked)
        it = MenuItem(
            text=text,
            cmd=(mii.wID - _ID_FIRST) if not mii.hSubMenu else -1,
            checked=bool(mii.fState & 0x8),
            enabled=not bool(mii.fState & 0x3),
            children=children,
            image=image)
        it.raw = (mii.fType, mii.hbmpItem or 0, mii.hbmpUnchecked or 0, mii.hbmpChecked or 0)
        items.append(it)
    # 先頭・末尾・連続の区切りを落とす
    out = []
    for it in items:
        if it.separator and (not out or out[-1].separator):
            continue
        out.append(it)
    while out and out[-1].separator:
        out.pop()
    return out


def _safe_bitmap(hbmp):
    try:
        return _bitmap_bytes(hbmp)
    except Exception:
        return None


def _data_object(paths, hwnd):
    """同じフォルダの paths の IDataObject と、親フォルダの PIDL（呼び出し側で ILFree）。"""
    pidls = []
    try:
        for p in paths:
            pidl = ctypes.c_void_p()
            hr = _shell32.SHParseDisplayName(os.path.normpath(p), None, ctypes.byref(pidl),
                                             0, None)
            if hr != 0 or not pidl.value:
                raise OSError("SHParseDisplayName hr=0x%08X" % (hr & 0xFFFFFFFF))
            pidls.append(pidl.value)
        folder = ctypes.c_void_p()
        child0 = ctypes.c_void_p()
        hr = _shell32.SHBindToParent(pidls[0], ctypes.byref(_IID_IShellFolder),
                                     ctypes.byref(folder), ctypes.byref(child0))
        if hr != 0:
            raise OSError("SHBindToParent hr=0x%08X" % (hr & 0xFFFFFFFF))
        try:
            kids = (ctypes.c_void_p * len(pidls))()
            kids[0] = child0.value
            for j in range(1, len(pidls)):
                f2 = ctypes.c_void_p()
                c2 = ctypes.c_void_p()
                if _shell32.SHBindToParent(pidls[j], ctypes.byref(_IID_IShellFolder),
                                           ctypes.byref(f2), ctypes.byref(c2)) == 0:
                    kids[j] = c2.value
                    _release(f2.value)
            pdo = ctypes.c_void_p()
            hr = _method(folder.value, 10, _HRESULT, _wt.HWND, _wt.UINT,
                         ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_GUID),
                         ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                folder.value, hwnd or None, len(pidls), kids, ctypes.byref(_IID_IDataObject),
                None, ctypes.byref(pdo))
            if hr != 0 or not pdo.value:
                raise OSError("GetUIObjectOf hr=0x%08X" % (hr & 0xFFFFFFFF))
        finally:
            _release(folder.value)
        parent = _shell32.ILClone(pidls[0])
        if parent:
            _shell32.ILRemoveLastID(parent)
        return pdo.value, parent
    finally:
        for p in pidls:
            _shell32.ILFree(p)


def open_menu(paths, hwnd=None):
    """paths（同じフォルダのもの）に対する純正の項目。取れなければ None。"""
    if not _IS_WIN or not paths:
        return None
    paths = [p for p in paths if p]
    first_dir = os.path.dirname(os.path.normpath(paths[0]))
    paths = [p for p in paths if os.path.dirname(os.path.normpath(p)) == first_dir][:64]
    clsids = find_handler_clsids()
    if not clsids:
        return None
    try:
        _ole32.CoInitializeEx(None, 0x2)            # STA（既に初期化済みでも可）
    except Exception:
        pass
    try:
        pdo, parent = _data_object(paths, hwnd)
    except Exception as e:
        _log("対象を作れない %r" % (e,))
        return None
    try:
        for clsid in clsids:
            unk = ctypes.c_void_p()
            hr = _ole32.CoCreateInstance(ctypes.byref(_guid(clsid)), None, 0x1,
                                         ctypes.byref(_IID_IShellExtInit), ctypes.byref(unk))
            if hr != 0 or not unk.value:
                _log("%s CoCreateInstance hr=0x%08X" % (clsid, hr & 0xFFFFFFFF))
                continue
            sei = unk.value
            cm = None
            hmenu = None
            try:
                hr = _method(sei, 3, _HRESULT, ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_void_p)(sei, parent, pdo, None)
                if hr != 0:
                    _log("%s Initialize hr=0x%08X" % (clsid, hr & 0xFFFFFFFF))
                    continue
                cm = _qi(sei, _IID_IContextMenu)
                if not cm:
                    continue
                hmenu = _user32.CreatePopupMenu()
                hr = _method(cm, 3, _HRESULT, _wt.HMENU, _wt.UINT, _wt.UINT, _wt.UINT,
                             _wt.UINT)(cm, hmenu, 0, _ID_FIRST, _ID_LAST, 0)
                if hr < 0:
                    _log("%s QueryContextMenu hr=0x%08X" % (clsid, hr & 0xFFFFFFFF))
                    continue
                cm3 = _qi(cm, _IID_IContextMenu3)
                cm2 = None if cm3 else _qi(cm, _IID_IContextMenu2)
                try:
                    items = _read_menu(hmenu, cm2, cm3)
                finally:
                    _release(cm3)
                    _release(cm2)
                if not items:
                    _log("%s 項目なし" % clsid)
                    continue
                _log("%s 項目 %s" % (clsid, [i.text for i in items if not i.separator]))
                sess = ShellMenuSession(cm, hmenu, hwnd, items)
                cm = None
                hmenu = None
                return sess
            finally:
                if hmenu:
                    _user32.DestroyMenu(hmenu)
                _release(cm)
                _release(sei)
        return None
    finally:
        _release(pdo)
        if parent:
            _shell32.ILFree(parent)


# 直近のセッション（メニューを作り直すたびに前のものを閉じる）
_current = []


def open_current(paths, hwnd=None):
    close_current()
    try:
        s = open_menu(paths, hwnd)
    except Exception as e:
        _log("失敗 %r" % (e,))
        s = None
    if s is not None:
        _current.append(s)
    return s


def close_current():
    while _current:
        try:
            _current.pop().close()
        except Exception:
            pass
