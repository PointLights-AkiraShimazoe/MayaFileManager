# Maya 起動環境と検証

## 対象

`core/maya_version.py` の `launch_maya()`、`_clean_launch_env()`、`_resolve_local_path_entries()`。
最終照合日: 2026-11-18。対応コード: v0.9.24 / `4cfb440b1ca1ee6c3fd7641c200441d2df77ff4a`。

Maya 2027 が PATH 内の未信頼ジャンクションを WinError 448 で拒否すると、Arnold の依存 DLL を読み込めない場合があります。標準のクリーン起動では子プロセスへ渡す環境の写しを整えます。Windows ではローカル固定ディスク上の絶対パスだけを実パスへ解決し、ネットワーク・UNC・リムーバブル・相対パス・空項目・解決不能項目は維持します。親プロセスと OS の環境変数は変更しません。明示的な起動プロファイルの追加環境変数は、この処理の後に適用されます。

## 図

- [構成図](../architecture_maya_launch.html) / [編集用 JSON](architecture_maya_launch.architecture.json)
- [処理フロー](../workflow_maya_launch.html) / [編集用 JSON](workflow_maya_launch.workflow.json)
- [ソース対応表](maya_launch_paths.json)

パスはリポジトリ相対表記です。個別 PC の配置先・実機ログ・ローカルビルド記録は含めません。Archify の固定 UI は英語です。

## 検証・再生成

回帰テスト: `python tests/offscreen/test_maya_launch_path_resolve.py`。
ローカル固定ディスク限定、ネットワーク等の除外、失敗時の保持、親環境の保全、実ジャンクションの解決を検証します。

Archify の `bin/archify.mjs` を用いて次の各組み合わせを `validate`、`deliver`（`--quality showcase --json`）します。

| 種類 | 入力 | 出力 |
| --- | --- | --- |
| architecture | docs/diagrams/architecture_maya_launch.architecture.json | docs/architecture_maya_launch.html |
| workflow | docs/diagrams/workflow_maya_launch.workflow.json | docs/workflow_maya_launch.html |

生成後、各 HTML に `node docs/diagrams/inject-paths.mjs <HTML> docs/diagrams/maya_launch_paths.json` を実行します。
2026-11-18 検証: 回帰テスト全項目成功。両図の Archify validate / deliver 成功（9/9、エラー0、警告0）。今回追加した文書・図にPC固有の配置パスが残っていないことを検索で確認済み。実 GUI の目視確認は今回の整理では行いません。
