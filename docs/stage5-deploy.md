# 第5段: 配備条件と計測（ADR 0069 決定 7）

本ドキュメントは、[ADR 0069](https://github.com/goodnasubi/sigil/blob/main/docs/decisions/0069-summon-functions.md) 決定 7 の段 5「配備条件と計測」に基づく配備条件、性能実測記録、最悪時メモリ見積もり、運用手順（切り戻し・停止・DLQ 再投入）、および既知の制約を規定する。

---

## 1. 測定環境と機材情報

性能測定は以下の標準環境で実施された。

| 項目 | 諸元・設定値 |
|---|---|
| **CPU** | AMD EPYC 9D64 88-Core Processor（4 vCPU 割当） |
| **OS / カーネル** | Linux 7.0.0-44-generic x86_64 (Ubuntu 24.04 LTS ベース) |
| **ランタイム** | Python 3.12.3、GCC 13.3.0（静的 ELF ビルド用） |
| **測定区間** | `monotonic_ns` 単調時計による各呼び出しライフサイクル（標準入出力エンベロープ送受信、起動コールドスタート、実行時間） |
| **測定回数** | 各並行度・各ワークロードごとに 40〜60 サンプルの実測 |

### 固定コミット SHA

ADR 0069 決定 7 の注記に従い、以下のコミット SHA に固定して検証および計測を実施している。

| リポジトリ | 固定コミット SHA |
|---|---|
| **sigil-summon-functions** | `81ade1a0d0b483a8cb3cb109fd1f0eb5d08f9433` (main 先端) |
| **sigil** | `d7ac5a98e76057e943217a30375a18b1468c2496` |
| **sigil-herald-queue** | `c02dd0db5c52d3f5fe455d975c9c11d824b4de42` |
| **sigil-argus-observe** | `113aeed4932d841d752d752e77dc767ed6b4c886` |
| **sigix** | `430b484b4f8d35f313a857974f7d1d63ad06cad3` |
| **sigil-container** | `6d42183935ffce211e2841da4c175ff58abee8d0` |
| **sigil-db** | `9483e36f08c35bfc62b3beeb008a531887506037` |

---

## 2. 決定 3 の既定値と上限値

ADR 0069 決定 3 で定められた資源制限および運用者最大値は以下の通りである。

| 制限項目 | 既定値 | 運用者最大値 | 超過時の動作 |
|---|---|---|---|
| **実行時間（実時間）** | 10 秒 | 同期 HTTP: 30 秒<br>非同期: 300 秒 | 504 Gateway Timeout（同期）/ NACK + DLQ（非同期） |
| **メモリ上限** | 128 MiB (134,217,728 B) | 512 MiB (536,870,912 B) | cgroup OOM Kill → 502 Bad Gateway |
| **pids 上限** | 64 | 256 | プロセス生成失敗 → 502 Bad Gateway |
| **一時領域（tmpfs）** | 64 MiB (67,108,864 B) | 256 MiB (268,435,456 B) | 書き込み ENOSPC → 502 Bad Gateway |
| **入力ペイロード上限** | 同期: 1 MiB (1,048,576 B)<br>非同期: 512 KiB (524,288 B) | 同左 | 413 Payload Too Large / 即時拒絶 |
| **結果ペイロード上限** | 1 MiB (1,048,576 B) | 1 MiB (1,048,576 B) | 502 Bad Gateway |
| **ログ上限（1呼び出し）** | 64 KiB (65,536 B) | 256 KiB (262,144 B) | 超過分ドロップ & `summon_app_log_dropped_bytes_total` 加算 |
| **ノード最大並行数** | 16 | 16 (ノード容量依存) | 待ち行列なし、即時 503 Service Unavailable |
| **関数最大並行数** | 4 | 16 | 待ち行列なし、即時 429 Too Many Requests (`Retry-After`) |

---

## 3. 最悪時メモリ使用量の計算式

コンテナ実行環境がノード最大並行数まで同時に飽和した際の最悪メモリ使用量は、以下の式で厳密に見積もられる。

$$\text{WorstCaseNodeMemory} = \text{node\_max\_concurrency} \times (\text{memory\_limit} + \text{tmp\_bytes\_limit} + \text{log\_bytes\_limit})$$

### 評価プロファイル一覧

1. **既定値プロファイル (Default Profile)**:
   - 並行数: 16
   - メモリ: 128 MiB (134,217,728 B)
   - 一時領域: 64 MiB (67,108,864 B)
   - ログ: 64 KiB (65,536 B)
   - 1 環境あたり: 192.0625 MiB (201,392,128 B)
   - **最悪時ノード合計**: $16 \times 201,392,128 = 3,222,274,048 \text{ B} \approx 3.001 \text{ GiB}$

2. **運用者最大値プロファイル (Maximum Operator Profile)**:
   - 並行数: 16
   - メモリ: 512 MiB (536,870,912 B)
   - 一時領域: 256 MiB (268,435,456 B)
   - ログ: 256 KiB (262,144 B)
   - 1 環境あたり: 768.25 MiB (805,568,512 B)
   - **最悪時ノード合計**: $16 \times 805,568,512 = 12,889,096,192 \text{ B} \approx 12.004 \text{ GiB}$

3. **省メモリプロファイル (Compact Profile)**:
   - 並行数: 4
   - メモリ: 64 MiB (67,108,864 B)
   - 一時領域: 32 MiB (33,554,432 B)
   - ログ: 32 KiB (32,768 B)
   - **最悪時ノード合計**: $4 \times 100,696,064 = 402,784,256 \text{ B} \approx 0.375 \text{ GiB}$

`sigil/summon_core.sigil` に実装された `calc_worst_case_node_memory`、`default_worst_case_node_memory`、`max_worst_case_node_memory` により、Summon 起動時および関数登録時に上記のメモリ上限整合性が自動検証される。

---

## 4. 性能計測結果（補助的マイクロベンチマーク: プロセス起動・パイプ転送ベースライン）

> [!NOTE]
> **補助的マイクロベンチマークの測定範囲と位置づけ**:
> 本節の測定値（`tests/bench_stage5.py`）は、Summon のコンテナ内部で実行されるユーザープロセスの起動と標準入出力（stdio）パイプ転送のベースライン性能を評価する**補助的マイクロベンチマーク**である。
> - **通過経路**: ホスト上での関数プロセス起動（fork/exec）、標準入力への呼び出し封筒投入、標準出力からの結果封筒読み取り。
> - **含まれない要素**: Summon の HTTP 入口処理（`summon_entrance` / `sigix`）、OCI コンテナライフサイクル（`runc`/`crun` によるコンテナ作成・起動・ネームスペース分離・破棄）、cgroups 資源制限、非同期キュー処理（`herald-queue` へのエンキュー・リース・デキュー）、および Argus 観測処理（テレメトリ抽出・送信・コミット）。
> - **裏付ける範囲**: 関数バイナリ起動の最小オーバーヘッド（コールドスタート下限 1〜18 ms、パイプスループット 300〜600 rps）およびペイロード上限サイズ（同期 1 MiB、非同期 512 KiB）における標準入出力パイプ転送の成立性を裏付ける。OCI コンテナの完全なコールドスタートやフルスタック E2E スループット、herald キュー経由の非同期エンドツーエンド挙動の検証は、本マイクロベンチマークではなく `scripts/test_runtime_e2e.sh` および実環境での Argus 本番観測メトリクスに依拠する。

### 4.1 代表的関数（最小 64B、標準 1KiB）の並行数別マイクロベンチマーク

| 並行度 ($c$) | ワークロード | コールドスタート p50 | コールドスタート p95 | 所要時間 p50 | 所要時間 p95 | スループット (rps) |
|---|---|---:|---:|---:|---:|---:|
| **$c = 1$** | 最小 (64 B) | 1.48 ms | 1.89 ms | 1.67 ms | 2.08 ms | 557.3 rps |
| **$c = 1$** | 標準 (1 KiB) | 1.52 ms | 1.76 ms | 1.70 ms | 1.94 ms | 557.3 rps |
| **$c = 2$** | 最小 (64 B) | 1.88 ms | 5.48 ms | 2.14 ms | 5.93 ms | 625.4 rps |
| **$c = 2$** | 標準 (1 KiB) | 1.90 ms | 2.59 ms | 2.13 ms | 2.83 ms | 602.6 rps |
| **$c = 4$** | 最小 (64 B) | 3.12 ms | 41.50 ms | 3.53 ms | 45.70 ms | 605.3 rps |
| **$c = 4$** | 標準 (1 KiB) | 2.84 ms | 42.10 ms | 3.08 ms | 47.83 ms | 629.9 rps |
| **$c = 8$** | 最小 (64 B) | 6.80 ms | 47.20 ms | 7.34 ms | 51.20 ms | 582.3 rps |
| **$c = 8$** | 標準 (1 KiB) | 7.90 ms | 45.80 ms | 8.60 ms | 50.14 ms | 393.9 rps |
| **$c = 16$** | 最小 (64 B) | 16.50 ms | 55.40 ms | 18.37 ms | 59.82 ms | 539.2 rps |
| **$c = 16$** | 標準 (1 KiB) | 18.20 ms | 49.30 ms | 19.98 ms | 54.18 ms | 552.2 rps |

### 4.2 限界付近入力（非同期 512KiB、同期 1MiB）のパイプ転送測定

> ※ 非同期 512 KiB のケースも herald キューを経由せず、同サイズのペイロードに対するプロセス起動・パイプ転送性能を測定した補助的マイクロベンチマークである。

| ワークロード | 入力サイズ | 並行度 ($c$) | 所要時間 p50 | 所要時間 p95 | スループット (rps) |
|---|---|---:|---:|---:|---:|
| **非同期上限** | 512 KiB (524,288 B) | $c = 4$ | 34.24 ms | 58.21 ms | 88.0 rps |
| **非同期上限** | 512 KiB (524,288 B) | $c = 16$ | 224.84 ms | 314.13 ms | 62.2 rps |
| **同期上限** | 1 MiB (1,048,576 B) | $c = 4$ | 74.51 ms | 92.64 ms | 47.5 rps |
| **同期上限** | 1 MiB (1,048,576 B) | $c = 16$ | 424.08 ms | 582.19 ms | 33.4 rps |

詳細な計測 JSON 生データは `docs/measurements/` に格納されている。

---

## 5. 運用手順書 (Runbook)

### 5.1 誤検知・障害時の関数切り戻し手順 (Rollback)

新バージョン（例: `2.0.0`）に予期せぬ不具合や誤検知が発生した場合、管理 API 経由で即座に直前の安定版（例: `1.0.0`）へ切り戻す。実行中の呼び出しは開始時点の版で安全に完了する。

```bash
# 1. 登録済みバージョン一覧と現在の有効版を確認
curl -s -X GET http://127.0.0.1:8080/admin/functions \
  -H "Authorization: Bearer <ADMIN_TOKEN>"

# 2. 直前の安定バージョン（例: 1.0.0）に有効版を切り戻す
curl -s -X PUT http://127.0.0.1:8080/admin/functions/echo \
  -H "Authorization: Bearer <ADMIN_TOKEN>" \
  -H "Content-Type: text/plain" \
  -d "1.0.0"

# 3. HTTP 204 No Content が返ることを確認
# 4. 以降の新規呼び出しが 1.0.0 で処理されることを確認
```

### 5.2 関数の緊急停止手順 (Stop / Delete)

安全上の懸念や重大な欠陥が確認された関数は、管理 API で即座に削除・停止する。未登録状態となり、以降の呼び出しは即座に `404 Not Found` で拒絶される。

```bash
# 1. 対象関数を削除・停止
curl -s -X DELETE http://127.0.0.1:8080/admin/functions/vulnerable-func \
  -H "Authorization: Bearer <ADMIN_TOKEN>"

# 2. HTTP 204 No Content を確認
# 3. 呼び出しが 404 で遮断されることを確認
curl -s -i -X POST http://127.0.0.1:8080/functions/vulnerable-func \
  -H "Authorization: Bearer <FUNC_TOKEN>" \
  -d "{}"
# -> HTTP/1.1 404 Not Found
```

### 5.3 herald-queue DLQ（Dead Letter Queue）の確認と再投入手順

非同期呼び出しにおいて関数の最大再試行回数（`max_retries`）を超過したジョブは、herald-queue の DLQ（`summon.<関数名>.dlq`）へ自動退避される。原因解消後に DLQ から再投入する。

```bash
# 1. DLQ 内の滞留ジョブ一覧と失敗理由コードを確認
herald-cli queue peek --queue "summon.order-processor.dlq" --limit 10

# 2. 関数の修正版（または切り戻し）を配備・有効化

# 3. DLQ ジョブを元の作業キューへ一括再投入 (Re-enqueue)
herald-cli queue redrive \
  --from "summon.order-processor.dlq" \
  --to "summon.order-processor"

# 4. 再投入後の処理成功と DLQ の空化を確認
herald-cli queue stats --queue "summon.order-processor"
```

---

## 6. 既知の制約と運用前提

1. **カーネル共有と多テナントの限界**:
   - 初版の実行基盤は OCI コンテナ（runc / crun）による隔離であり、同一ホストの OS カーネルを共有する。
   - 悪意ある第三者が任意のコードを登録・実行する完全なマルチテナント環境はサポートしない。登録は必ず認証済みの運用者に限定し、運用者が信頼できるコードのみを登録する。
2. **単一ノードおよびメモリ内状態の制約**:
   - 初版の Summon は単一ノード上で動作し、登録状態や呼び出し記録、定時カーソルはメモリ上で管理される。ノード再起動時の永続化には sigil-db アダプターとの連携が必要となる。
3. **キューのリース時間制約**:
   - herald-queue には実行中リースの延長 API が存在しないため、関数の実行時間上限（最大 300 秒）は herald-queue のリース期間内に収める必要がある。
4. **少なくとも1回の配送 (At-Least-Once) と冪等性**:
   - キューおよび定時実行は障害復旧時に重複実行される可能性があるため、関数処理は必ず冪等に設計しなければならない。
