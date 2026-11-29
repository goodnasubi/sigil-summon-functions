# sigil-summon-functions 実装完了記録（ADR 0020 G2 関門記録）

- **文書状態**: G2 完了記録
- **対象**: ADR 0069「サーバーレス関数実行環境（sigil-summon-functions）」決定 7 段 5（Issue #9）
- **日付**: 2026-11-29（JST）
- **レーン**: E
- **担当**: agy（ローカル agy）
- **公開関門の扱い**: **G2 は外部公開を承認しない**。外部公開の承認は ADR 0020 決定 3 の G3 でリポジトリ所有者が決定する。

---

## 1. 概要

本記録は、[ADR 0069](https://github.com/goodnasubi/sigil/blob/main/docs/decisions/0069-summon-functions.md) 決定 7 段 5「配備条件と計測」の実装完了に伴い、[ADR 0020](https://github.com/goodnasubi/sigil/blob/main/docs/decisions/0020-p1-security-addendum.md) に規定されたセキュリティ関門 G2（段階の完了の確認）の適合状況を記録するものである。

---

## 2. ADR 0020 各決定の適合確認

### 2.1 決定 1: 暗号の定数時間の実装
- **判定**: **対象外（N/A）**
- **理由**: `sigil-summon-functions` は OCI コンテナ実行、HTTP 入口、キュー連携、観測機構を束ねる制御層であり、独自の暗号アルゴリズム（AES、ChaCha20、SHA-256、ECDSA 等）を直接実装しない。認証トークンの検証は上位仕様（ADR 0037 / sigil-rune-auth）に準拠した標準的な検証ルーチンに委任しているため、本リポジトリ内に定数時間を要求される暗号プリミティブは存在しない。

### 2.2 決定 2: 変異ファジング試験
- **判定**: **適合 (Pass)**
- **実施内容**:
  - `sigil/stage5_deploy_test.sigil` において、外部から供給される登録宣言 JSON を対象とした変異ファジング試験を実装。
  - 決定論的擬似乱数生成器（Park-Miller LCG、固定シード `20261129`）を用いて、以下の2系統のファジング試験を実施:
    1. **確実に不正な破損入力の拒絶試験 (`test_fuzzing_broken_inputs`)**: 宣言 JSON の切り詰め（末尾欠落）および構文破損入力を 100 反復生成し、パーサーが誤って `Ok` を返さず確実に `Err` で拒絶することを明示的にアサーション検証。
    2. **有効になり得る変異入力の安全性試験 (`test_fuzzing_arbitrary_mutations`)**: 全長を維持した任意のバイト変異入力を 100 反復生成し、パニック・スタック枯渇・無限ループを起こすことなく安全に `Ok` または `Err` を返すことを検証。
  - 上記の安全なエラー処理と非クラッシュ性を、SIR 評価器（evaluator）およびネイティブバイナリ双方で検証完了。

### 2.3 決定 3: 公開前のセキュリティレビュー
- **判定**: **適合 (Pass)**
- **実施内容**:
  - **G1（脅威と対策）**: ADR 0069 §12 において、入力・認証・秘密・資源・隔離の 5 観点に対する脅威と緩和策が網羅されている。
  - **G2（本記録）**: 第 5 段の配備条件と計測、最悪メモリ見積もり、運用手順書、ファジングおよび上限強制テストを完了し、本記録を策定。
  - **G3（所有者による外部公開判断）**: 本 PR は G2 の完了を以てクローズし、外部公開は行わない。

### 2.4 決定 4: DoS の上限と最悪メモリ使用量
- **判定**: **適合 (Pass)**
- **実施内容**:
  - **資源上限の厳格な強制**:
    - 実行時間（同期 10 秒 / 最大 30 秒、非同期 10 秒 / 最大 300 秒）
    - メモリ（既定 128 MiB / 最大 512 MiB）
    - pids（既定 64 / 最大 256）
    - 一時領域（既定 64 MiB / 最大 256 MiB）
    - 入力本文（同期 1 MiB、非同期 512 KiB）
    - 結果本文（1 MiB）
    - ログ量（既定 64 KiB / 最大 256 KiB）
    - 上記の運用者最大値を超える関数登録は `400 Bad Request` で拒絶することを `test_denial_of_exceeded_limits` で検証。
  - **並行数飽和時の即時拒絶**:
    - 無制限のキュー滞留を防止するため、関数並行数上限（既定 4）超過時は即座に `429 Too Many Requests`、ノード並行数上限（既定 16）超過時は即座に `503 Service Unavailable` を返す。`test_concurrency_saturation_behavior` で検証完了。
  - **最悪メモリ使用量の算定**:
    - $\text{WorstCaseNodeMemory} = \text{node\_max\_concurrency} \times (\text{memory\_limit} + \text{tmp\_bytes\_limit} + \text{log\_bytes\_limit})$
    - 既定値プロファイル: $16 \times (134,217,728 + 67,108,864 + 65,536) = 3,222,274,048 \text{ B} \approx 3.001 \text{ GiB}$
    - 運用者最大プロファイル: $16 \times (536,870,912 + 268,435,456 + 262,144) = 12,889,096,192 \text{ B} \approx 12.004 \text{ GiB}$
    - `sigil/summon_core.sigil` に計算関数を配備し、`test_decision3_limits_and_worst_case_memory` で値の一致を検証。
    - ※なお、起動時・登録経路でのノード物理容量との比較・自動拒絶は行われないため（個々の資源上限検査のみ）、ノード容量との整合性は運用者が手動で確認することを前提とする。

---

## 3. 固定コミット SHA 一覧

| リポジトリ | コミット SHA | 役割 |
|---|---|---|
| **sigil-summon-functions** | `81ade1a0d0b483a8cb3cb109fd1f0eb5d08f9433` | 実装対象 (main 先端) |
| **sigil** | `d7ac5a98e76057e943217a30375a18b1468c2496` | 言語コンパイラ・ランタイム |
| **sigil-herald-queue** | `c02dd0db5c52d3f5fe455d975c9c11d824b4de42` | キュー連携・DLQ |
| **sigil-argus-observe** | `113aeed4932d841d752d752e77dc767ed6b4c886` | 観測・テレメトリ |
| **sigix** | `430b484b4f8d35f313a857974f7d1d63ad06cad3` | HTTP 入口プロキシ |
| **sigil-container** | `6d42183935ffce211e2841da4c175ff58abee8d0` | OCI コンテナ実行基盤 |
| **sigil-db** | `9483e36f08c35bfc62b3beeb008a531887506037` | 永続化データベース |
