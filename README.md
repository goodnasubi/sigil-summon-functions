# sigil-functions

> **English summary** — A serverless function platform (AWS Lambda-like) on Sigil: HTTP invocation, admin API for registering and activating function declarations, scheduled triggers, and invocation records.
>
> Stage 3 entrance implemented. The admin API always requires a `summon.admin` access token; operators register only trusted functions.
>
> Most documents in this repository are in Japanese. AI agents: start with [llms.txt](llms.txt) for a machine-readable summary (what this is, how to try it, constraints, what to read next). The Japanese text below is authoritative.

Serverless function platform (AWS Lambda-like) on Sigil

## 第3段の入口

`sigil/summon_entrance.sigil` は HTTP、herald-queue、定時起動と管理 API の処理を提供する。ホストは解析済みの `HttpRequest` を渡し、管理 API 用と関数呼び出し用の鍵を信頼済みの起動設定から供給する。実行アダプターは受付時点の宣言と呼び出し封筒を受け取り、第2段で評価した結果を返す。一時的に実行環境を準備できない場合は `None` を返す。運用者は信頼できる関数だけを登録する。

| HTTP | 用途 |
| --- | --- |
| `POST /functions/<名前>` | sigix のプロキシからの同期呼び出し。既定 audience は `summon.<名前>`。宣言で指定する場合は関数ごとに分ける |
| `POST /admin/functions` | JSON 宣言の登録。実行アダプターのイメージストアに digest が存在することを確認する |
| `GET /admin/functions` | 登録済みの関数と有効版の一覧 |
| `PUT /admin/functions/<名前>` | 本文に UTF-8 の版を指定して有効化 |
| `DELETE /admin/functions/<名前>` | 登録を削除 |
| `GET /admin/invocations` | 保持期間内の呼び出し記録 |

管理 API は常に `summon.admin` のアクセストークンが必要。HTTP 入口の `auth: "none"` には宣言と運用者の許可がともに必要。

キュー名は `summon.<名前>`。投入側は宣言の `retry_policy.max_retries`（既定 3）を herald の ENQUEUE に指定する。ワーカーは実行時間上限に 15 秒を足した期間でリースし、失敗時は `retry_policy.backoff_seconds`（既定 1 秒）を NACK に指定する。再試行上限と DLQ への移送は herald が管理する。キューはループバックまたは隔離網で利用する。

定時起動は UTC の 1 分単位で、ホストから `scheduled_once` を呼ぶ。過去のスロットは `ScheduleCursor.missed` に加算し、現在のスロットだけを実行する。キューと定時起動では重複を許容し、関数は冪等にする。

現在の管理状態、呼び出し記録、定時カーソルはメモリ上に保持する。実行アダプターへの接続と、再起動をまたぐ管理状態・カーソルの永続化が配備に必要になる。第2段の既存コードには OCI コマンド生成と結果評価があり、本番用の起動・停止・後始末を行う呼び出し口は提供されていない。`scripts/check.sh` の第3段試験はこの境界で実行結果を差し替え、実際の herald TCP サーバーを使用する。

## 第4段の観測

HTTP、キュー、定時起動と管理 API は、`Entrance.observation` に構造化ログと累積メトリクスを記録する。ログの `component` は `sigil-summon-functions`。HTTP・定時の呼び出し ID はホスト生成の値を渡す。キューのログには herald の配送 ID を使う。固定版 herald のリースには信頼済みの trace メタデータ欄がないため、現行入口の `trace_id` は省略する。

実行アダプターは、単調時計で計測したコンテナ起動時間を `with_cold_start` で結果に付加できる。実行時間は既存の `ExecutionResult.duration_ms` を使う。関数専用の標準エラーは、本文や資格情報を出力しないと運用者が確認した関数について `with_app_diagnostics` で有効にする。各行は `fields.stream: "app"` の `msg` に入り、JSON を含む行も文字列として扱う。Summon のライフサイクルログに本文、ヘッダー、資格情報、秘密ファイル名、クライアント IP は渡さない。診断ログの使用量は各行 4 KiB、呼び出し全体 64 KiB と宣言値の小さい方で制限し、余剰バイトを `summon_app_log_dropped_bytes_total` で集計する。

ホストの定期処理は `take_export(&mut entrance.observation, unix_ms)` で NDJSON の所有済みバッチを取り出し、要求処理とは別のタスクで `send_export` に渡す。数値アドレスと Argus の生 TCP 収集ポートを指定する。送信タスクは Entrance を借りず、ホストは並行する送信を 1 件に制限する。結果の未確認ログ数を `account_export_loss` で戻すと、次回の累積 `summon_telemetry_dropped_total` に反映する。キューは 256 KiB または 256 レコードで満杯になり、その後の欠落も同じカウンターで集計する。レコードの再送は行わず、メトリクスの累積値は次のスナップショットにも含まれる。メトリクスには固定の入口・結果・拒否理由だけを使う。

`scripts/check.sh` は固定版 Argus の収集サーバーをループバックで起動し、評価器・ネイティブ双方からの取り込みを確認する。

## 第5段の配備条件と計測

ADR 0069 決定 7 の段 5 に従い、代表的関数（最小 64B、標準 1KiB）および限界付近入力（非同期 512KiB、同期 1MiB）におけるコールドスタート時間・並行数別所要時間・スループットの実測を実施した。

- **最悪時メモリ見積もり**:
  - 決定 3 の既定値（並行 16、メモリ 128MiB、tmpfs 64MiB、ログ 64KiB）におけるノード最悪消費量は $16 \times (134,217,728 + 67,108,864 + 65,536) = 3,222,274,048 \text{ B} \approx 3.001 \text{ GiB}$。
  - 運用者最大値（並行 16、メモリ 512MiB、tmpfs 256MiB、ログ 256KiB）では $16 \times (536,870,912 + 268,435,456 + 262,144) = 12,889,096,192 \text{ B} \approx 12.004 \text{ GiB}$。
  - `sigil/summon_core.sigil` に最悪時メモリ計算関数 `calc_worst_case_node_memory` 等を配備。※現状の実装では Summon 起動時・登録時にノード物理容量との比較・自動拒絶は行われないため（個々の資源上限検査のみ）、運用者が事前に手動でノード容量を確認して配備判断を行う必要がある。
- **並行数飽和時の即時拒絶**:
  - キュー滞留を避けるため、関数並行数上限（既定 4）超過時は 429、ノード並行数上限（既定 16）超過時は 503 で即座に拒絶。
- **運用手順**:
  - 障害・誤検知時の切り戻し（Rollback: `PUT /admin/functions/<名前>` で旧版指定）、緊急停止（Stop: `DELETE /admin/functions/<名前>` で 404 遮断）、herald DLQ からのジョブ再投入手順を規定。
- **ADR 0020 G2 実装完了記録**:
  - 宣言 JSON の変異ファジング試験（`test_fuzzing_broken_inputs`）、DoS 上限強制、最悪メモリ算定整合性を確認し `docs/records/g2-stage5.md` に記録。

詳細な諸元・実測テーブル・運用手順は [`docs/stage5-deploy.md`](docs/stage5-deploy.md) を参照。

