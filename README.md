# sigil-functions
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
