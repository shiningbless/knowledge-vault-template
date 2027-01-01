# Knowledge Vault Template

日本語の知識庫をローカルで管理します。SQLiteに文書と変更履歴を保存し、同じDB内に全文索引、関係、任意の意味検索用ベクトルを持たせます。CodexとClaude Codeは同じCLIから読み書きします。

**文書の正本は `vault.sqlite` です。** Markdownは閲覧と `rg` 検索用の読み取り専用キャッシュです。既存のリンクを保つため、文書と同じ相対パスに出力します。手で上書きしてもDBには反映されません。

## 最初の検索

macOSまたはLinuxでPython 3.13、SQLite（FTS5とtrigram対応）、ripgrepを用意します。モデルとAPIキーは不要です。リポジトリのルートで実行します。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export VAULT_ROOT="$HOME/KnowledgeVaultDemo"
.venv/bin/python setup_vault.py --demo
./memory edges 展示会 --at 2025-03-31
./memory related 展示会 --at 2025-04-01
./memory grep '指定漏れ|再発防止'
```

架空の展示会の主担当は3月31日まで青木、4月1日から山田です。関連検索では山田の所属先もたどれます。正規表現検索はファイル名、行番号、該当行を返します。

## 自分の知識庫を作る

```sh
unset VAULT_ROOT
.venv/bin/python setup_vault.py
.venv/bin/python setup_vault.py --project 読書会
printf '# 読書会の進め方\n\n開催前に候補の本を集める。\n' | ./memory put 'ノウハウ/読書会.md' --revision new
./memory read 'ノウハウ/読書会.md'
./memory backup
```

既定の保存場所は `~/KnowledgeVault` です。初回作成は空の保存先を指定してください。すでにあるフォルダは上書きしません。新しい端末やシェルでも同じ `VAULT_ROOT` を指定します。コードと個人データを別の場所に置き、DB、バックアップ、生成した文書は公開しないでください。

## 旧版を使っている場合

1. 旧版の書き込みを止め、知識庫全体をバックアップします。保存先と未反映の変更を確認します。
2. 新しいコードを用意して、既存の知識庫を `VAULT_ROOT` に指定します。旧版で `VAULT_STATE` を指定した場合は同じ設定を使います。
3. 一度だけ `./memory migrate` を実行します。対象のMarkdownをDBに取り込み、ハッシュを照合して初回スナップショットを保存し、元の位置に読み取り専用の文書を出力します。旧版の `memory.sqlite` は変更しません。
4. `./memory stats`、`./memory check` と検索結果を確認します。旧版の編集コマンドは使わず、以後の更新は新しいCLIから行います。

既定の正本は `$VAULT_ROOT/.memory/vault.sqlite` です。対象はルートのダッシュボードとメモ、および「プロジェクト」「ノウハウ」「知識」の下のMarkdownです。資料内のMarkdownも含めます。隠し項目、リンク、テンプレート、node_modules、copilotは除きます。添付ファイル、ルールの設定、テンプレートは別途保管してください。

## Codex と Claude Code でルールを自動反映する

新しい知識庫では初期化時にこの知識庫専用のフックを登録します。既存の知識庫では、更新したツールのルートで保存先を指定して次を実行してください。個人用の知識庫を別の場所に移した場合も同じ手順でパスを更新できます。

```sh
export VAULT_ROOT="$HOME/KnowledgeVault"
.venv/bin/python install_hooks.py
```

- Codexでは Settings → Hooks または CLI の `/hooks` で、対象の知識庫にある `vault_rules.py` のコマンドを確認し、信頼するフックだけを承認してください。
- Claude Code では `/hooks` で設定を確認してください。設定の変更を承認する画面が表示されたら、対象の知識庫とコマンドを確認してください。
- フックが読み込まれた会話では、次の入力時かツール操作時に変更を検知します。会話の一斉送信や過去のメッセージの書き換えは行いません。現在の設定をまだ読み込んでいない会話では再開が必要になる場合があります。

[動作範囲と確認方法](OPERATIONS.md#ルールの自動反映)も参照してください。

## 意味検索を追加する

```sh
.venv/bin/python -m pip install -r requirements-semantic.txt
.venv/bin/python models.py
./memory sync --embed
./memory similar "発注ミスを防ぐには" --limit 5
```

モデルの取得時に[多言語E5の配布元](https://huggingface.co/intfloat/multilingual-e5-small)に接続し、SHA-256を照合します。検索はローカルで行います。AIクライアントへのデータ提供範囲は各クライアントの設定を確認してください。

[版を指定した更新、履歴、検索、バックアップと復旧](OPERATIONS.md)も参照してください。テストは `.venv/bin/python -B -m unittest -v` で実行できます。
