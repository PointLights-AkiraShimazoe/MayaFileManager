# Maya File Manager (MFM)

**v0.9 系（開発版）** — Maya 2023〜2027 対応のスタンドアロン＆Maya内蔵ファイルマネージャー。
PySide2（Maya 2023/2024）/ PySide6（Maya 2025〜2027）両対応。

> 1.0 未満のため、設定ファイルの形式や一部の挙動は予告なく変わることがあります。
> 変更点は [CHANGELOG.md](CHANGELOG.md) を参照してください。

> **2026-12-02: リポジトリの履歴を書き換えました。** clone して使っている方は、
> `git fetch origin` の後に `git reset --hard origin/main`（手元に変更が無い場合）を実行するか、
> clone し直してください。リリース（インストーラ・zip）を使っている方は対応不要です。

## できること

- **Miller カラム**でのブラウジング（深さ上限・カラム幅記憶・平坦表示）
- **サムネイル表示**（画像／Maya のスウォッチ。表示サイズはモード毎に記憶）
- **DCC 連携** — Maya / Blender へ Open・Import・Reference。対象形式のみ反応
- **シーンクリーンアップ** — Maya で開く前に、エラー・警告の元（無いプラグイン等）を一覧にして直す
- **圧縮ファイルの閲覧** — zip / tar の中身をカラムでたどる（読み取り専用）
- **外部連携バッジ** — Git / Subversion / Perforce / クラウドの状態表示
- **ファイル操作** — コピー・移動・削除（Undo 可）・バッチリネーム

## インストール

[Releases](https://github.com/PointLights-AkiraShimazoe/MayaFileManager/releases)
から Windows 用インストーラー（`MayaFileManager_vX.X.X_Setup.exe`）を取得してください。

### ⚠ 「Windows によって PC が保護されました」が出ます

実行すると Microsoft Defender SmartScreen が止めます。これは
**コード署名証明書を使っていないため**で、ウイルスや不具合を意味する
ものではありません。Windows は署名の無いアプリを一律に「不明な発行元」
として扱います。

実行するには:

1. 警告画面の **「詳細情報」** をクリック
2. 現れた **「実行」** を押す

一度通せば、その PC では次回から出ません。

> **自己署名の証明書では解消しません。** SmartScreen は証明書を信頼
> ストアに入れたかどうかではなく、発行元の «実績（レピュテーション）» で
> 判断するためです。解消するには公的に信頼される証明書で継続的に署名して
> 実績を積む必要があり、現状はそこに費用をかけていません。

### ファイルの確認（任意）

署名の代わりに、各リリースへ `SHA256SUMS.txt` を添付しています。
ダウンロードしたファイルが配布物と同一かを確かめられます。

```powershell
Get-FileHash -Algorithm SHA256 .\MayaFileManager_vX.X.X_Setup.exe
```

| Mayaバージョン | Python | Qtバインディング | 対応状況 |
|---|---|---|---|
| 2023 / 2024 | 3.9 / 3.10 | PySide2 | ✓ |
| 2025 / 2026 | 3.11 | PySide6 | ✓ |
| 2027 | 3.13 | PySide6 | ✓ |

---

## ディレクトリ構成

```
MayaFileManager/
├── main.py                  # エントリーポイント（スタンドアロン / Maya プラグイン）
├── config/
│   └── default_settings.json
├── core/
│   ├── compat.py            # PySide2/6 互換レイヤー
│   ├── maya_version.py      # Maya インストール検索・ファイルバージョン検出・起動
│   ├── settings_manager.py  # JSON 永続化（グローバル / Maya バージョン別）
│   ├── bookmark_manager.py  # ブックマーク CRUD・ツリー管理
│   ├── file_operations.py   # コピー・移動・削除・バッチリネーム・FBX・自動命名
│   └── thumbnail_generator.py # 非同期サムネイル生成（LRU キャッシュ付き）
└── ui/
    ├── launcher_dialog.py   # Maya バージョン選択 & 起動ダイアログ
    ├── main_window.py       # メインウィンドウ（ドック・メニュー・ツールバー）
    ├── browser_panel.py     # ファイルブラウザ（カラム / リスト / サムネイル）
    ├── bookmark_panel.py    # ブックマークパネル（ツリー・D&D）
    └── preset_editor.py     # リファレンスプリセットエディタ
```

---

## 起動方法

### スタンドアロン（Maya 外）

```bash
# Launcher ダイアログから Maya バージョンを選択して起動
python main.py

# Launcher をスキップしてマネージャーを直接開く
python main.py --no-launcher
```

### Maya 内（シェルフボタン / userSetup.py）

```python
import sys
sys.path.insert(0, r"C:/path/to/MayaFileManager")
import main
main.show_in_maya()
```

### Maya プラグインとして登録

```
Plug-in Manager → MayaFileManager/main.py を登録
→ メニューバーに "File Manager" が追加される
```

---

## 状態の保存先

```
~/.maya_file_manager/
    settings.json          ← 設定（全 Maya 共通）
    state_global.json      ← UI 状態（全 Maya 共通）
    state_maya_2023.json   ← Maya 2023 専用オーバーライド
    state_maya_2024.json   ← Maya 2024 専用オーバーライド
```

---

## 主要機能一覧

| カテゴリ | 機能 |
|---|---|
| **ブラウザ** | カラム / リスト / サムネイルビュー切替 |
| | 最大カラム深度設定 |
| | ドライブスイッチ |
| | テキストフィルタ |
| | ソート（名前 / 種類 / 更新日時） |
| **ファイル操作** | コピー・移動・削除（複数選択可） |
| | バッチリネーム（replace / prefix / suffix / sequence / regex） |
| | 関連付けアプリで開く |
| | エクスプローラーで表示 |
| **Maya 連携** | Maya でOpen / Import / Reference |
| | FBX Import / Export |
| | D&D でインポート・オープン |
| | シーンクリーンアップ（開く前に、無いプラグイン・USD の設定ノード・dx11Shader の参照編集などを点検して直す。既定 OFF） |
| **ブックマーク** | フォルダ・ディレクトリ・ファイルのブックマーク |
| | D&D で並べ替え・フォルダ整理 |
| | カラーラベル |
| | Maya バージョン別 / 共通切替 |
| **履歴** | 保持件数設定可 |
| | Maya バージョン別 / 共通切替 |
| **クイックナビ** | プリセット切替可能なナビゲーションボタン |
| **自動命名** | ディレクトリ別ルール・シーケンス番号 |
| **リファレンスプリセット** | Namespace・ファイル・コンストレイン・スクリプトをセットで保存・適用 |
| **サムネイル** | LRU キャッシュ・非同期生成・EXR/HDR 対応 |
| **状態管理** | 全設定を Maya から独立した JSON で管理 |
| | グローバル / Maya バージョン別オーバーライド |

---

## 不具合の報告

ヘルプ › **ログを書き出して報告...** から、直近 3 日分のログを 1 つの zip にまとめて報告できます。

1. 「フォルダ名・ファイル名を伏せる」を選びます（既定は ON）。
   - ON: ログの中のパスのフォルダ名・ファイル名を、伏せた名前（`d1`、`f1.ma` など）に置き換えて zip にします。
     同じ名前はいつも同じ記号になり、ドライブ文字と拡張子は残ります。
   - OFF: 名前をそのまま入れます。原因を突き止める精度は上がります。書き出す前に、
     作者が名前を見ることと下の「ログの報告と秘密保持」への同意を確認します。
2. 報告のしかたを選びます。
   - **メールで報告**: akira-shimazoe@pointlights.co.jp 宛のメールが開きます。zip はご自身で添付してください。
     本文は入った状態で開くので、内容を確かめ、分かる範囲で記入して送ってください。
     メールアプリが開けない時は本文を表示するので、「コピー」で写して送ってください。
   - **ログ書き出しのみ**: zip を作るだけです。
3. zip の保存先を選ぶと、zip を選んだ状態でフォルダが開きます。

zip に入るもの: `~/.maya_file_manager/logs/` の直近 3 日分のログ（大きいものは末尾だけ）、
`crash.log`・`error.log`、版と OS の情報（`system_info.txt`）。設定ファイルは入りません。

スクリプトエディターに出る行のうち、Manager が出したものは `[Maya File Manager]` で始まります。
シーンを開く前後にも区切りの行が出るので、その間の Error / Warning は Maya がシーンを読み込む時に出したものです。

## 依存パッケージ

| パッケージ | 用途 | 必須 |
|---|---|---|
| PySide2 または PySide6 | UI | ✅ |
| send2trash | ゴミ箱への削除 | 任意 |
| opencv-python | EXR/HDR サムネイル | 任意 |

```bash
pip install send2trash
pip install opencv-python  # EXR サポートが必要な場合
```

---

## 今後の実装予定（TODO）

- [ ] 設定ダイアログ（UI）
- [ ] クイックナビプリセットエディタ（UI）
- [ ] リファレンス内容変更エディタ（既存 Reference の編集）
- [ ] バッチリネームダイアログ（UI）
- [ ] 重複フォルダ検出・統合表示
- [ ] 自動命名ルールエディタ（UI）
- [ ] FBX Export ダイアログ（オプション付き）
- [ ] 選択ファイル以下の重複フォルダ表示
- [ ] Maya との双方向 D&D（Maya ビューポートへのドロップ）

[Maya 起動環境と検証](docs/diagrams/README_maya_launch.md)

## ログの報告と秘密保持

ヘルプ › **ログを書き出して報告...** で作者（株式会社PointLights for entertainment 島添 聡）に送られたログは、次のとおり扱います。

- 受け取ったログは、Maya File Manager の不具合の調査と修正のためだけに使います。
- 第三者に渡したり、公開したりしません（GitHub の Issue などにも載せません）。
- 調査が終わったら、受け取ったログは削除します。
- 既定ではフォルダ名・ファイル名を伏せた zip になります。伏せずに送った場合は、
  ログに含まれるフォルダ名・ファイル名を作者が見ることを許可し、この内容に同意したものとします。
