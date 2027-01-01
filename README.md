# Knowledge Vault Template

仕事や暮らしの記録をMarkdownで残し、過去の判断や担当の変化をSQLiteで調べるための日本語テンプレートです。CodexとClaude Codeで同じノートとルールを使えます。検索にサーバーやAPIキーは要りません。

> 「展示会の3月末の担当は？」「担当交代後の所属は？」「前回の発注で何が起きた？」を架空の記録で試せます。

## 最初の検索

macOSまたはLinuxで、Python 3.13とFTS5のtrigramに対応したSQLiteを使います。リポジトリのルートで実行してください。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export VAULT_ROOT="$HOME/KnowledgeVaultDemo"
.venv/bin/python setup_vault.py --demo
./memory edges 展示会 --at 2025-03-31
./memory related 展示会 --at 2025-04-01
./memory text 用紙
```

3月31日は青木、4月1日は山田と所属先の企画班が表示されます。全文検索は用紙の指定漏れを記録した行を返します。

## 自分の知識庫を作る

```sh
unset VAULT_ROOT
.venv/bin/python setup_vault.py
.venv/bin/python setup_vault.py --project 読書会
./memory sync
./memory check
```

既定の保存先は `~/KnowledgeVault` です。作成コマンドは既存フォルダを上書きしません。別の場所を使う場合は、初期化と検索の両方で同じ `VAULT_ROOT` を指定してください。

| 保存先 | 内容 |
| --- | --- |
| ダッシュボード.md | テーマ、次の行動、予定 |
| プロジェクト/ | テーマごとの概要、作業表、判断、実行ログ |
| ノウハウ/ | 複数のテーマで使う手順 |
| 知識/ | 事実、関係、出典 |
| テンプレート/ | 新しいテーマや手順のひな型 |
| AGENTS.md、CLAUDE.md | AIが記録を読むときと残すときの共通ルール |
| .memory/ | 再生成できる非公開の索引とDBバックアップ |

公開用コードと個人のデータは分けて保存します。リポジトリの `template/` には公開できるひな型だけを置いてください。個人用の知識庫やDBを公開リポジトリにコピーしないでください。

## 意味検索を追加する場合

```sh
.venv/bin/python -m pip install -r requirements-semantic.txt
.venv/bin/python models.py
./memory sync --embed
./memory similar "発注ミスを防ぐには" --limit 5
```

モデルの取得時に[多言語E5の配布元](https://huggingface.co/intfloat/multilingual-e5-small)に接続し、ファイルのSHA-256を照合します。検索処理はローカルで行います。AIクライアントに渡す情報は各クライアントの設定を確認してください。

## 運用とテスト

[記録の追加・時点検索・監査・復旧の手順](OPERATIONS.md)を参照してください。テストは `.venv/bin/python -B -m unittest -v` で実行できます。テスト用の記録は一時ディレクトリに作成します。
