# -*- coding: utf-8 -*-
"""クラウドストレージ（OneDrive / Dropbox / Google Drive）プロバイダ。

- 検出（ルート特定）:
    OneDrive     … 環境変数 OneDrive / OneDriveConsumer / OneDriveCommercial
    Dropbox      … %APPDATA%\\Dropbox\\info.json（personal/business の path）
    Google Drive … Drive for desktop の仮想ドライブ（ローカル固定ドライブで
                   ボリューム名が "Google Drive"）または ~/Google Drive
- 状態: Windows のクラウドファイル属性（lstat の st_file_attributes のみ、
  外部ツール不要・軽量）
    RECALL_ON_DATA_ACCESS / OFFLINE → オンラインのみ
    PINNED                          → 常にこのデバイスに保持
    それ以外                        → ローカルにあり
  ※「同期中」は属性から判定できないため表示しない（正直に非対応）。
- 操作: 常に保持（attrib +P -U）/ オンラインのみ（attrib -P +U）/ Webで表示
"""
from core.diag import swallow as _swallow  # r112
from core import child_launch as _cl

import json
import os

from .base import (_child_env, Provider, ST_ONLINE_ONLY, ST_LOCAL, ST_PINNED, norm, run,
                   is_under)
# 属性定数の単一の真実は core/cloud_state.py（r83。サムネ抑止と共用）
from core.cloud_state import (ATTR_DEHYDRATED as _ATTR_DEHYDRATED,
                              ATTR_PINNED as _ATTR_PINNED)


def _gdrive_roots():
    roots = []
    if os.name != "nt":
        return roots
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        for c in "DEFGHIJKLMNOPQRSTUVWXYZ":
            root = c + ":\\"
            # DRIVE_FIXED(3) のみ照会。ネットワークドライブ(4)は絶対に触らない
            if k32.GetDriveTypeW(root) != 3:
                continue
            buf = ctypes.create_unicode_buffer(261)
            ok = k32.GetVolumeInformationW(root, buf, 261, None, None, None,
                                           None, 0)
            if ok and buf.value.lower().startswith("google drive"):
                roots.append(root.rstrip("\\"))
    except Exception as _e:
        _swallow(_e, "core/integrations/cloud_provider.py:44 _gdrive_roots")
    p = os.path.join(os.path.expanduser("~"), "Google Drive")
    try:
        if os.path.isdir(p):
            roots.append(p)
    except Exception as _e:
        _swallow(_e, "core/integrations/cloud_provider.py:50 _gdrive_roots")
    # Drive for desktop が割り当てたドライブ文字（レジストリ）。ボリューム名や
    # ドライブの種類が環境で違い、上の判定だけでは見つからないことがあった
    # （ユーザー報告 2026-12-09: Google Drive のファイルで右クリックの動作が出ない）。
    for letter in _gdrive_registry_letters():
        r = letter + ":\\"                     # ドライブ直下（"P:" だと相対パスになる）
        if r.rstrip("\\") not in roots and r not in roots and os.path.isdir(r):
            roots.append(r)
    return roots


def _gdrive_registry_letters():
    """HKCU\\Software\\Google\\DriveFS の割り当て文字（無ければ []）。"""
    out = []
    if os.name != "nt":
        return out
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Google\DriveFS") as k:
            for name in ("DefaultMountPoint", "MountPoint"):
                try:
                    v, _t = winreg.QueryValueEx(k, name)
                    if isinstance(v, str) and v[:1].isalpha():
                        out.append(v[:1].upper())
                except OSError:
                    pass
            try:
                v, _t = winreg.QueryValueEx(k, "PerAccountPreferences")
                for acc in (json.loads(v) or {}).get("per_account_preferences", []):
                    mp = ((acc or {}).get("value") or {}).get("mount_point_path", "")
                    if isinstance(mp, str) and mp[:1].isalpha():
                        out.append(mp[:1].upper())
            except (OSError, ValueError, AttributeError):
                pass
    except OSError:
        pass
    except Exception as _e:
        _swallow(_e, "core/integrations/cloud_provider.py _gdrive_registry_letters")
    return list(dict.fromkeys(out))


# Google Drive の仮想ドライブの直下にあるフォルダ名（英語・日本語）。パスがこれで
# 始まっていれば、そのドライブを Google Drive として扱う（ドライブを調べに行かない）。
_GDRIVE_TOP = {"my drive", "shared drives", "other computers",
               "マイドライブ", "共有ドライブ", "パソコン"}


def _gdrive_root_by_path(path, force=False):
    """パスがドライブ直下の «Shared drives»«マイドライブ» 等（Google Drive の直下の名前）で
    始まっていれば、そのドライブ直下を返す。Windows 以外は None（force はテスト用）。"""
    import ntpath
    if (os.name != "nt" and not force) or not path:
        return None
    p = ntpath.normpath(path)
    drive, rest = ntpath.splitdrive(p)
    if len(drive) != 2 or drive[1] != ":":
        return None
    first = rest.strip("\\/").split("\\")[0].lower() if rest.strip("\\/") else ""
    return (drive.upper() + "\\") if first in _GDRIVE_TOP else None


def _active_hwnd():
    """拡張の画面（共有など）の親にする窓。取れなければ None。"""
    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        try:
            from PySide2.QtWidgets import QApplication  # type: ignore
        except Exception:
            return None
    try:
        w = QApplication.activeWindow()
        return int(w.winId()) if w is not None else None
    except Exception:
        return None


def _session_actions(sess):
    """純正の項目（ShellMenuSession）を右クリックの項目の形にする。"""
    def conv(items):
        out = []
        for it in items:
            if it.separator:
                out.append((None, None))
                continue
            extra = {}
            if it.image:
                extra["image"] = it.image          # 純正の絵（無い項目は純正も絵無し）
            if it.checked:
                extra["checked"] = True
            if not it.enabled:
                extra["enabled"] = False
            if it.children:
                extra["children"] = conv(it.children)
                out.append((it.text, None, extra))
                continue

            def _run(s=sess, i=it):
                s.invoke(i)
            out.append((it.text, _run, extra))
        return out
    return conv(sess.items)


def _shell_actions(service, paths, fallback=None):
    """サービスの純正の右クリック項目を、右クリックの項目の形にする。

    純正の項目は専用スレッドで作る（OneDrive・Dropbox は 0.4〜2 秒かかる）。
    0.15 秒以内に出来ればそのまま返す。間に合わなければ «読み込み中…» の項目を返し、
    出来たらメニュー側で差し替える（extra["pending"]）。出来なかった時は fallback() の項目。
    取れなければ []（呼び出し側は従来の項目にする）。"""
    if not paths or os.environ.get("MFM_NO_SHELL_EXT"):
        return []
    try:
        import time
        from core.i18n import tr
        from core.integrations import cloud_shell
        t0 = time.perf_counter()
        fut = cloud_shell.open_async(service, list(paths), _active_hwnd())
        sess = fut.wait(0.15)
    except Exception as _e:
        _swallow(_e, "core/integrations/cloud_provider.py _shell_actions")
        return []

    def _log_time(what):
        try:
            from core.integrations.manager import _ilog
            _ilog("cloud_shell: %s %s %.0fms" % (service, what, (time.perf_counter() - t0) * 1000))
        except Exception:
            pass
    if fut.done():
        _log_time("取得" if sess is not None else "取れない")
        return _session_actions(sess) if sess is not None else []

    def resolve():
        s = fut.result
        _log_time("取得（後から）" if s is not None else "取れない（後から）")
        acts = _session_actions(s) if s is not None else []
        if not acts and fallback is not None:
            try:
                acts = fallback()
            except Exception as _e:
                _swallow(_e, "core/integrations/cloud_provider.py _shell_actions fallback")
                acts = []
        return acts
    return [(tr("読み込み中…", "Loading…"), None,
             {"enabled": False, "pending": (fut, resolve)})]


def service_app_exe(service):
    """クラウドのサービスのアプリ本体（右クリックの見出しにアプリ自身のアイコンを出すため）。
    無ければ None。ファイルを開かず、場所を調べるだけ。"""
    import glob
    env = os.environ.get
    cands = []
    if service == "Google Drive":
        for base in (env("ProgramFiles"), env("ProgramW6432")):
            if base:
                cands += sorted(glob.glob(os.path.join(base, "Google", "Drive File Stream", "*",
                                                       "GoogleDriveFS.exe")), reverse=True)
    elif service == "OneDrive":
        for base in (env("LOCALAPPDATA"),):
            if base:
                cands.append(os.path.join(base, "Microsoft", "OneDrive", "OneDrive.exe"))
        for base in (env("ProgramFiles"), env("ProgramFiles(x86)")):
            if base:
                cands.append(os.path.join(base, "Microsoft OneDrive", "OneDrive.exe"))
    elif service == "Dropbox":
        for base in (env("ProgramFiles"), env("ProgramFiles(x86)"), env("LOCALAPPDATA")):
            if base:
                cands.append(os.path.join(base, "Dropbox", "Client", "Dropbox.exe"))
    for c in cands:
        try:
            if os.path.isfile(c):
                return c
        except OSError:
            pass
    return None


def _onedrive_home(account_key, spo_resource):
    """OneDrive の Web のホーム。会社・学校のアカウント（Business1 等）は SharePoint の
    個人用サイト、個人のアカウントは onedrive.live.com。"""
    spo = (spo_resource or "").strip()
    if spo.startswith("https://"):
        return spo.rstrip("/") + "/_layouts/15/onedrive.aspx"
    if str(account_key).lower().startswith("business"):
        return "https://www.office.com/onedrive"
    return "https://onedrive.live.com/"


class CloudProvider(Provider):
    key = "cloud"
    label = "Cloud"

    def __init__(self):
        super().__init__()
        self.roots = []      # [(service, root_path), ...]
        self._web_home = {}  # {norm(root): Web のアドレス}（OneDrive の会社のアカウント等）

    def detect(self):
        try:
            roots = []
            for env in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
                v = os.environ.get(env)
                if v and os.path.isdir(v):
                    roots.append(("OneDrive", os.path.normpath(v)))
            # レジストリのアカウント設定（既定外の場所・複数アカウントに対応）
            if os.name == "nt":
                try:
                    import winreg
                    base = r"Software\Microsoft\OneDrive\Accounts"
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as k:
                        i = 0
                        while True:
                            try:
                                sub = winreg.EnumKey(k, i)
                            except OSError:
                                break
                            i += 1
                            try:
                                with winreg.OpenKey(k, sub) as sk:
                                    uf, _t = winreg.QueryValueEx(sk, "UserFolder")
                                    if uf and os.path.isdir(uf):
                                        roots.append(("OneDrive", os.path.normpath(uf)))
                                        try:
                                            spo, _t = winreg.QueryValueEx(sk, "SPOResourceId")
                                        except OSError:
                                            spo = ""
                                        self._web_home[norm(uf)] = _onedrive_home(sub, spo)
                            except OSError:
                                pass
                except Exception as _e:
                    _swallow(_e, "core/integrations/cloud_provider.py:90 detect")
            for base in (os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")):
                if not base:
                    continue
                info = os.path.join(base, "Dropbox", "info.json")
                try:
                    with open(info, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    for acc in data.values():
                        p = acc.get("path") if isinstance(acc, dict) else None
                        if p and os.path.isdir(p):
                            roots.append(("Dropbox", os.path.normpath(p)))
                except Exception as _e:
                    _swallow(_e, "core/integrations/cloud_provider.py:103 detect")
            for r in _gdrive_roots():
                roots.append(("Google Drive", os.path.normpath(r)))
            # 重複除去
            seen = set()
            self.roots = []
            for svc, r in roots:
                k = norm(r)
                if k not in seen:
                    seen.add(k)
                    self.roots.append((svc, r))
            # Windows なら常に有効。登録の無い Google Drive もパス（«Shared drives» 等）から
            # 見つけられるようにする（service_for）。判定は文字列だけなので軽い。
            self.available = os.name == "nt"
            self.info = {"roots": self.roots}
        except Exception:
            self.available = False

    def service_for(self, path: str):
        d = norm(path)
        best = None
        for svc, r in self.roots:
            k = norm(r)
            if is_under(d, k):                   # r137: ドライブ直下のルート対応
                if best is None or len(k) > len(norm(best[1])):
                    best = (svc, r)
        if best is None:
            g = _gdrive_root_by_path(path)
            if g:
                best = ("Google Drive", g)
                self.roots.append(best)          # 次からは一覧で見つかる
        return best

    def find_root(self, directory: str):
        s = self.service_for(directory)
        return s[1] if s else None

    def fetch_status(self, root: str, directory: str):
        out = {}
        svc = self.service_for(root)
        if svc and svc[0] == "Google Drive":
            # Drive for desktop は Windows のクラウド属性を付けないので、属性から
            # «ローカルにあり» と出すと誤り。状態は出さない（正直に非対応）。
            return out
        try:
            names = os.listdir(directory)
        except OSError:
            return {}
        for n in names:
            p = os.path.join(directory, n)
            try:
                st = os.lstat(p)
                attrs = getattr(st, "st_file_attributes", 0)
            except OSError:
                continue
            if attrs & _ATTR_DEHYDRATED:
                state = ST_ONLINE_ONLY
            elif attrs & _ATTR_PINNED:
                state = ST_PINNED
            else:
                state = ST_LOCAL
            out[norm(p)] = state
        return out

    # --- 操作 -------------------------------------------------------------
    def _attrib(self, flags, paths):
        def _go():
            import threading

            def _run():
                for p in paths:
                    args = ["attrib"] + flags + [p]
                    try:
                        if os.path.isdir(p):
                            args += ["/S", "/D"]
                    except Exception as _e:
                        _swallow(_e, "core/integrations/cloud_provider.py:167 _run")
                    run(args, timeout=60.0)
            threading.Thread(target=_run, daemon=True).start()
        return _go

    def _web_url(self, svc, root, path):
        from urllib.parse import quote
        import ntpath                           # Windows のパスとして扱う（テストは Linux でも回る）
        if root.endswith(":"):
            root += "\\"                       # "P:" はそのドライブの現在のフォルダを指してしまう
        try:
            rel = ntpath.relpath(path, root).replace("\\", "/")
        except ValueError:
            rel = ""
        if rel == ".":
            rel = ""
        if svc == "Dropbox":
            return "https://www.dropbox.com/home/" + quote(rel)
        if svc == "OneDrive":
            return self._web_home.get(norm(root)) or "https://onedrive.live.com/"
        # Google Drive: ファイルの ID は手元から取れないので、名前で検索した画面を開く
        name = ntpath.basename(path.rstrip("\\/"))
        parts = [x for x in rel.split("/") if x and x != "."]
        if len(parts) <= 1:                     # ドライブ直下・«共有ドライブ» 等そのもの
            if parts and parts[0].lower() in ("shared drives", "共有ドライブ"):
                return "https://drive.google.com/drive/shared-drives"
            return "https://drive.google.com/drive/my-drive"
        return "https://drive.google.com/drive/search?q=" + quote(name)

    def actions(self, root: str, paths):
        from core.i18n import tr
        paths = list(paths)
        svc = self.service_for(root)
        name = svc[0] if svc else "Cloud"
        # 2026-12-11（ユーザー指示「アイコンや文言は純正と合わせて」「Dropbox・OneDrive の
        # 中のメニューが通常といっしょになってない」）: エクスプローラーの純正の右クリックから
        # そのサービスの項目をそのまま取り出す（文言・絵・チェック・サブメニューまで純正どおり）。
        shell_acts = _shell_actions(name, paths,
                                    lambda: self._plain_actions(root, paths, name))
        if shell_acts:
            return shell_acts
        return self._plain_actions(root, paths, name)

    def _plain_actions(self, root, paths, name):
        """純正の右クリックが使えない時の項目。"""
        from core.i18n import tr
        if name == "Google Drive":
            # 拡張が使えない時（Windows 以外・未インストール等）:
            # Drive for desktop は «常に保持／空き領域を増やす» を外から切り替えられない
            # （attrib が効かない）。効かない項目は出さず、Web で開く・エクスプローラーで
            # 表示（そこの右クリックで «オフラインで使用可能» を選べる）を出す。
            acts = []
            if paths:
                target = paths[0]

                def _reveal(p=target):
                    try:
                        _cl.popen(["explorer", "/select,", os.path.normpath(p)], env=_child_env())
                    except Exception as _e:
                        _swallow(_e, "core/integrations/cloud_provider.py _reveal")
                acts.append((tr("エクスプローラーで表示（オフライン設定はそこの右クリック）",
                                "Show in Explorer (set offline there)"), _reveal))
        else:
            acts = [
                (tr("常にこのデバイスに保持", "Always keep on this device"),
                 self._attrib(["+P", "-U"], paths)),
                (tr("空き領域を増やす（オンラインのみ）", "Free up space (online-only)"),
                 self._attrib(["-P", "+U"], paths)),
                (None, None),
            ]
        if paths:
            url = self._web_url(name, root, paths[0])

            def _open(u=url):
                import webbrowser
                from core.file_operations import external_app as _external_app
                try:
                    with _external_app():
                        webbrowser.open(u)
                except Exception as _e:
                    _swallow(_e, "core/integrations/cloud_provider.py:203 _open")
            if name == "Google Drive" and "/search?" in url:
                acts.append((tr("Google ドライブの Web で探す", "Find on Google Drive web"), _open))
            else:
                acts.append((tr("%s の Web で表示", "View on %s web") % name, _open))
        return acts
