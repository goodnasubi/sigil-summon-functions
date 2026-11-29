#!/usr/bin/env bash
set -euo pipefail

sigil_sha=d7ac5a98e76057e943217a30375a18b1468c2496
container_sha=6d42183935ffce211e2841da4c175ff58abee8d0
herald_sha=c02dd0db5c52d3f5fe455d975c9c11d824b4de42
argus_sha=113aeed4932d841d752d752e77dc767ed6b4c886
herald_db_sha=9483e36f08c35bfc62b3beeb008a531887506037
rust_version=1.100.0
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

fetch_pinned() {
  local url=$1 sha=$2 dir=$3
  git init -q "$dir"
  git -C "$dir" fetch --no-tags --depth=1 "$url" "$sha"
  git -C "$dir" checkout --detach FETCH_HEAD
  test "$(git -C "$dir" rev-parse HEAD)" = "$sha"
  test -z "$(git -C "$dir" status --porcelain --untracked-files=all)"
}

sigil_root=${SIGIL_SOURCE:-"$scratch/sigil"}
if [[ -z ${SIGIL_SOURCE:-} ]]; then
  fetch_pinned https://github.com/goodnasubi/sigil.git "$sigil_sha" "$sigil_root"
fi
test "$(git -C "$sigil_root" rev-parse HEAD)" = "$sigil_sha"
test -z "$(git -C "$sigil_root" status --porcelain --untracked-files=all)"

container_root=${CONTAINER_SOURCE:-"$scratch/container"}
if [[ -z ${CONTAINER_SOURCE:-} ]]; then
  fetch_pinned https://github.com/goodnasubi/sigil-container.git "$container_sha" "$container_root"
fi
test "$(git -C "$container_root" rev-parse HEAD)" = "$container_sha"
test -z "$(git -C "$container_root" status --porcelain --untracked-files=all)"

cargo_target=${CARGO_TARGET_DIR:-target}
if [[ ! -x "$sigil_root/$cargo_target/release/sigil" ]]; then
  cd "$sigil_root"
  rustup toolchain install "$rust_version" --profile minimal --component rustfmt --component clippy
  cargo +"$rust_version" fmt --check
  cargo +"$rust_version" clippy --locked --all-targets -- -D warnings
  cargo +"$rust_version" build --locked --release --bin sigil
fi
sigil="$sigil_root/$cargo_target/release/sigil"

root="$scratch/root"
mkdir -p "$root"
cp "$repo_root"/sigil/*.sigil "$root/"
cp "$repo_root/Sigil.toml" "$root/"
# P5-2 container モジュールを配置
cp -r "$container_root/container" "$root/"
if [[ -d "$container_root/db" ]]; then
  cp -r "$container_root/db" "$root/"
fi

"$sigil" fmt --check "$repo_root"/sigil/*.sigil

run_entry() {
  local entry=$1 label=$2 evaluator native
  "$sigil" check --root "$root" "$root/$entry.sigil"
  evaluator=$("$sigil" run --root "$root" "$root/$entry.sigil" main | tail -n 1)
  if [[ "$evaluator" != 0 ]]; then
    printf '%s: evaluator test failed (%s)\n' "$label" "$evaluator" >&2
    exit 1
  fi
  "$sigil" build --root "$root" "$root/$entry.sigil" main -o "$scratch/$entry"
  native=$("$scratch/$entry" | tail -n 1)
  if [[ "$native" != 0 ]]; then
    printf '%s: native test failed (%s)\n' "$label" "$native" >&2
    exit 1
  fi
  printf '%s: evaluator and native tests passed.\n' "$label"
}

run_entry stage1_core_test "Stage 1 registration and invocation core"
run_entry stage2_execution_test "Stage 2 execution connection"

# 実 herald TCP サーバーと固定版データベースを、専用の試験ルートで使用する。
herald_root="$scratch/herald"
herald_db_root="$scratch/herald-db"
fetch_pinned https://github.com/goodnasubi/sigil-herald-queue.git "$herald_sha" "$herald_root"
fetch_pinned https://github.com/goodnasubi/sigil-db.git "$herald_db_sha" "$herald_db_root"
cp "$herald_root"/herald_{client,persistence,queue,server,wire}.sigil "$root/"
if [[ -d "$root/db" ]]; then
  mv "$root/db" "$scratch/container-db"
fi
cp -r "$herald_db_root/db" "$root/"
argus_root="$scratch/argus"
fetch_pinned https://github.com/goodnasubi/sigil-argus-observe.git "$argus_sha" "$argus_root"
cp "$argus_root"/argus_{observe,collect,receive,query,health}.sigil "$root/"
run_entry stage3_entrance_test "Stage 3 entrances and real herald TCP queue"

observe_entry="$root/stage4_observe_test.sigil"
"$sigil" check --root "$root" "$observe_entry"
SUMMON_ARGUS_TEST_DB="$scratch/argus-eval-db" "$sigil" run --root "$root" "$observe_entry" main > "$scratch/argus-eval.ndjson"
"$sigil" build --root "$root" "$observe_entry" main -o "$scratch/stage4_observe_test"
SUMMON_ARGUS_TEST_DB="$scratch/argus-native-db" "$scratch/stage4_observe_test" > "$scratch/argus-native.ndjson"
python3 "$repo_root/scripts/check_observe.py" "$scratch/argus-eval.ndjson" "$scratch/argus-native.ndjson"

run_entry stage5_deploy_test "Stage 5 deployment conditions, worst-case memory and operational procedures"

# Stage 5 計測スクリプトの実行と記録確認
if [[ -f "$repo_root/tests/bench_stage5.py" ]]; then
  bench_scratch="$scratch/measurements"
  mkdir -p "$bench_scratch"
  python3 "$repo_root/tests/bench_stage5.py" --output-dir "$bench_scratch" --verify
fi

# 実ランタイム (runc / crun) の E2E 統合試験
if [[ -x "$repo_root/scripts/test_runtime_e2e.sh" ]]; then
  "$repo_root/scripts/test_runtime_e2e.sh"
fi
