# -*- coding: utf-8 -*-
"""クラウドの右クリックの動作（ユーザー報告 2026-12-09:
«Google Drive のファイルに対する動作が右クリックメニューに無い。OneDrive や Dropbox も確認»）。

1) Google Drive はパス（«X:\\Shared drives\\…» など）からも見つける（ドライブを調べない）
2) Google Drive の項目は効くものだけ（エクスプローラーで表示・Web で探す）。
   attrib が効かない «常に保持／空き領域を増やす» は出さない。状態も出さない
3) OneDrive・Dropbox は今まで通り «常に保持／空き領域を増やす／Web で表示»
4) OneDrive の会社のアカウントは SharePoint の個人用サイトを開く
"""
from _common import *  # noqa: F401,F403
from _common import finish
from core.integrations import cloud_provider as cp

fails = []


def check(cond, msg):
    print(("OK   " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


# ── 1) パスからの判定 ───────────────────────────────────────────
f = cp._gdrive_root_by_path
check(f(r"P:\Shared drives\TeamShared\a.ma", force=True) == "P:\\", "«Shared drives» で始まれば Google Drive")
check(f(r"g:\マイドライブ\x\y.ma", force=True) == "G:\\", "«マイドライブ» で始まれば Google Drive")
check(f(r"S:\共有ドライブ\Proj", force=True) == "S:\\", "«共有ドライブ» も")
check(f(r"D:\users\OneDrive - Contoso\a.ma", force=True) is None, "OneDrive のパスは Google Drive ではない")
check(f(r"D:\Shared\a.ma", force=True) is None, "似た名前（Shared）は違う")
check(f(r"\\server\Shared drives\a", force=True) is None, "UNC は対象外")
check(f(r"P:\Shared drives\a.ma") is None or __import__("os").name == "nt",
      "Windows 以外では判定しない")

_orig = cp._gdrive_root_by_path
cp._gdrive_root_by_path = lambda p, force=False: _orig(p, force=True)
try:
    prov = cp.CloudProvider()
    prov.roots = [("OneDrive", r"D:\users\OneDrive - Contoso"), ("Dropbox", r"D:\users\Dropbox")]
    gd = prov.service_for(r"P:\Shared drives\TeamShared\Management\a.ma")
    check(gd == ("Google Drive", "P:\\"), "登録の無い Google Drive もパスで見つかる（%r）" % (gd,))
    check(("Google Drive", "P:\\") in prov.roots, "見つけた Google Drive は一覧に足す")

    # ── 2) Google Drive の項目 ───────────────────────────────────
    acts = prov.actions("P:\\", [r"P:\Shared drives\TeamShared\a.ma"])
    labels = [a for a, _f in acts if a]
    check(not any("常に" in a or "空き領域" in a for a in labels),
          "Google Drive には効かない «常に保持／空き領域を増やす» を出さない（%r）" % labels)
    check(any("エクスプローラー" in a for a in labels), "エクスプローラーで表示を出す")
    check(any("Google" in a and "Web" in a for a in labels), "Web で探すを出す")
    url = prov._web_url("Google Drive", "P:\\", r"P:\Shared drives\TeamShared\a b.ma")
    check(url == "https://drive.google.com/drive/search?q=a%20b.ma", "Web はファイル名で検索（%r）" % url)
    check(prov._web_url("Google Drive", "P:", r"P:\Shared drives") ==
          "https://drive.google.com/drive/shared-drives", "共有ドライブの直下は共有ドライブの一覧")
    check(prov.fetch_status("P:\\", r"P:\Shared drives") == {}, "Google Drive は状態を出さない（属性が無いため）")

    # ── 3) OneDrive・Dropbox は今まで通り ─────────────────────────
    for root, path in ((r"D:\users\OneDrive - Contoso", r"D:\users\OneDrive - Contoso\P\a.ma"),
                       (r"D:\users\Dropbox", r"D:\users\Dropbox\x\a.ma")):
        labels = [a for a, _f in prov.actions(root, [path]) if a]
        check(any("常に" in a for a in labels) and any("空き領域" in a for a in labels)
              and any("Web" in a for a in labels),
              "%s は «常に保持／空き領域を増やす／Web で表示»（%r）" % (root, labels))
    check(prov._web_url("Dropbox", r"D:\users\Dropbox", r"D:\users\Dropbox\x\a.ma").startswith(
          "https://www.dropbox.com/home/"), "Dropbox の Web は今まで通り")
finally:
    cp._gdrive_root_by_path = _orig

# ── 3b) 見出しのアイコンはサービスごと（アプリ本体のアイコン。無ければ雲の記号）────
from ui.dcc_header import integration_icon
for svc in ("Google Drive", "OneDrive", "Dropbox"):
    check(not integration_icon("cloud:" + svc).isNull(), "%s の見出しにアイコンが出る" % svc)
check(cp.service_app_exe("Unknown") is None, "知らないサービスは exe を探さない")

# ── 4) OneDrive の Web のホーム ──────────────────────────────────
check(cp._onedrive_home("Business1", "https://contoso-my.sharepoint.com/") ==
      "https://contoso-my.sharepoint.com/_layouts/15/onedrive.aspx", "会社のアカウントは SharePoint の個人用サイト")
check(cp._onedrive_home("Business1", "") == "https://www.office.com/onedrive", "SharePoint が分からない会社のアカウントは office.com")
check(cp._onedrive_home("Personal", "") == "https://onedrive.live.com/", "個人のアカウントは onedrive.live.com")

finish(not fails)
