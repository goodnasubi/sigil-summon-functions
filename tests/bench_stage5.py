#!/usr/bin/env python3
"""Stage 5 Auxiliary Microbenchmark: Process Spawn & Pipe I/O Baseline.

Measures host process spawn latency (cold start baseline) and stdio pipe
transfer latency per concurrency (c=1, 2, 4, 8, 16) for representative
(64B, 1KiB) and near-limit (512KiB async payload, 1MiB sync payload) workloads.

NOTE: This is an auxiliary microbenchmark intended to quantify bare host process
startup and stdio pipe I/O throughput. It explicitly isolates the process execution
baseline and DOES NOT traverse the full Summon invocation pipeline (HTTP proxy /
summon_entrance, OCI container create/start/delete, cgroup resource limits,
herald queue, and Argus observe pipeline).
Outputs measurement records to docs/measurements/.
"""

import argparse
import base64
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FIXED_EQUIPMENT = {
    "cpu": "AMD EPYC 9D64 88-Core Processor (4 vCPUs allocated)",
    "os": "Linux 7.0.0-44-generic x86_64",
    "python": sys.version.split()[0],
}

def detect_equipment() -> dict:
    cpu = "Unknown CPU"
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except Exception:
        cpu = platform.processor() or "Unknown CPU"

    os_info = f"{platform.system()} {platform.release()} {platform.machine()}"
    return {
        "cpu": cpu,
        "os": os_info,
        "python": sys.version.split()[0],
    }

def build_metadata(equipment: dict) -> dict:
    return {
        "benchmark_type": "auxiliary_microbenchmark_process_pipe",
        "measurement_scope": (
            "Host process spawn and stdio pipe transfer baseline. Excludes full Summon "
            "E2E path (OCI container create/start/delete, cgroup limits, herald queue, "
            "and Argus telemetry observe pipeline)."
        ),
        "equipment": equipment,
        "fixed_shas": {
            "sigil_summon_functions": "81ade1a0d0b483a8cb3cb109fd1f0eb5d08f9433",
            "sigil": "d7ac5a98e76057e943217a30375a18b1468c2496",
            "sigil_herald_queue": "c02dd0db5c52d3f5fe455d975c9c11d824b4de42",
            "sigil_argus_observe": "113aeed4932d841d752d752e77dc767ed6b4c886",
            "sigix": "430b484b4f8d35f313a857974f7d1d63ad06cad3",
            "sigil_container": "6d42183935ffce211e2841da4c175ff58abee8d0",
            "sigil_db": "9483e36f08c35bfc62b3beeb008a531887506037",
        },
        "measured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "measurement_interval": "monotonic_ns per host process lifecycle",
    }

def compile_test_runner(work_dir: str) -> str:
    c_source = os.path.join(work_dir, "runner.c")
    bin_path = os.path.join(work_dir, "runner")
    with open(c_source, "w", encoding="utf-8") as f:
        f.write(r"""#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>

int main(void) {
    char buf[65536];
    ssize_t n;
    size_t total = 0;
    while ((n = read(0, buf, sizeof(buf))) > 0) {
        total += n;
    }
    const char log_msg[] = "function executed successfully\n";
    (void)write(2, log_msg, sizeof(log_msg) - 1);
    const char res_env[] = "{\"status_code\":200,\"headers\":[],\"payload\":\"eyJyZXN1bHQiOiJva2luIn0=\"}\n";
    (void)write(1, res_env, sizeof(res_env) - 1);
    return 0;
}
""")
    subprocess.run(["gcc", "-O2", "-Wno-unused-result", c_source, "-o", bin_path], check=True)
    return bin_path

def percentile(values, p):
    if not values:
        return 0.0
    k = (len(values) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(values) - 1)
    d = k - f
    return values[f] + d * (values[c] - values[f])

def run_single_invocation(bin_path: str, payload_bytes: bytes) -> tuple[float, float, bool]:
    # Returns (cold_start_ms, total_duration_ms, success)
    b64_payload = base64.b64encode(payload_bytes).decode("ascii")
    envelope = json.dumps({
        "invocation_id": "bench-inv",
        "entry_kind": "http",
        "payload": b64_payload,
    }).encode("utf-8")

    try:
        t0 = time.monotonic_ns()
        proc = subprocess.Popen(
            [bin_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        t1 = time.monotonic_ns()
        cold_start_ms = (t1 - t0) / 1_000_000.0

        stdout_data, stderr_data = proc.communicate(input=envelope)
        t2 = time.monotonic_ns()
        total_duration_ms = (t2 - t0) / 1_000_000.0

        success = (proc.returncode == 0 and b'"status_code":200' in stdout_data)
        return cold_start_ms, total_duration_ms, success
    except Exception:
        return 0.0, 0.0, False

def benchmark_concurrency(bin_path: str, payload_size: int, concurrency: int, samples: int = 50):
    payload = b"x" * payload_size
    cold_starts = []
    durations = []
    failed_samples = 0

    # Warmup
    for _ in range(5):
        run_single_invocation(bin_path, payload)

    start_wall = time.monotonic_ns()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(run_single_invocation, bin_path, payload) for _ in range(samples)]
        for f in futures:
            cs, dur, ok = f.result()
            if ok:
                cold_starts.append(cs)
                durations.append(dur)
            else:
                failed_samples += 1
    end_wall = time.monotonic_ns()

    wall_s = (end_wall - start_wall) / 1_000_000_000.0
    throughput = len(durations) / wall_s if wall_s > 0 else 0.0

    cold_starts.sort()
    durations.sort()

    return {
        "concurrency": concurrency,
        "payload_bytes": payload_size,
        "samples": len(durations),
        "total_samples": samples,
        "successful_samples": len(durations),
        "failed_samples": failed_samples,
        "wall_time_seconds": round(wall_s, 4),
        "throughput_rps": round(throughput, 2),
        "cold_start_ms": {
            "p50": round(percentile(cold_starts, 50), 3),
            "p95": round(percentile(cold_starts, 95), 3),
            "min": round(cold_starts[0], 3) if cold_starts else 0.0,
            "max": round(cold_starts[-1], 3) if cold_starts else 0.0,
            "avg": round(sum(cold_starts) / len(cold_starts), 3) if cold_starts else 0.0,
        },
        "invocation_latency_ms": {
            "p50": round(percentile(durations, 50), 3),
            "p95": round(percentile(durations, 95), 3),
            "min": round(durations[0], 3) if durations else 0.0,
            "max": round(durations[-1], 3) if durations else 0.0,
            "avg": round(sum(durations) / len(durations), 3) if durations else 0.0,
        },
    }

def calculate_memory_worst_cases():
    cases = []
    # 1. Default limits (ADR 0069 Decision 3)
    c_default = 16
    mem_default = 128 * 1024 * 1024
    tmp_default = 64 * 1024 * 1024
    log_default = 64 * 1024
    worst_default = c_default * (mem_default + tmp_default + log_default)
    cases.append({
        "profile": "default",
        "node_max_concurrency": c_default,
        "memory_limit_bytes": mem_default,
        "tmp_bytes_limit": tmp_default,
        "log_bytes_limit": log_default,
        "worst_case_node_memory_bytes": worst_default,
        "worst_case_node_memory_gib": round(worst_default / (1024**3), 3),
        "formula": "node_max_concurrency * (memory_limit + tmp_bytes_limit + log_bytes_limit)",
    })

    # 2. Maximum operator limits (ADR 0069 Decision 3)
    c_max = 16
    mem_max = 512 * 1024 * 1024
    tmp_max = 256 * 1024 * 1024
    log_max = 256 * 1024
    worst_max = c_max * (mem_max + tmp_max + log_max)
    cases.append({
        "profile": "maximum_operator_limit",
        "node_max_concurrency": c_max,
        "memory_limit_bytes": mem_max,
        "tmp_bytes_limit": tmp_max,
        "log_bytes_limit": log_max,
        "worst_case_node_memory_bytes": worst_max,
        "worst_case_node_memory_gib": round(worst_max / (1024**3), 3),
        "formula": "node_max_concurrency * (memory_limit + tmp_bytes_limit + log_bytes_limit)",
    })

    # 3. Minimum / compact profile
    c_min = 4
    mem_min = 64 * 1024 * 1024
    tmp_min = 32 * 1024 * 1024
    log_min = 32 * 1024
    worst_min = c_min * (mem_min + tmp_min + log_min)
    cases.append({
        "profile": "compact",
        "node_max_concurrency": c_min,
        "memory_limit_bytes": mem_min,
        "tmp_bytes_limit": tmp_min,
        "log_bytes_limit": log_min,
        "worst_case_node_memory_bytes": worst_min,
        "worst_case_node_memory_gib": round(worst_min / (1024**3), 3),
        "formula": "node_max_concurrency * (memory_limit + tmp_bytes_limit + log_bytes_limit)",
    })
    return cases

def main():
    parser = argparse.ArgumentParser(
        description="Stage 5 Auxiliary Microbenchmark: Process Spawn & Pipe I/O Baseline."
    )
    dest_group = parser.add_mutually_exclusive_group()
    dest_group.add_argument(
        "--output-dir",
        "-o",
        type=str,
        help="Output directory to save measurement records (e.g., $scratch/measurements).",
    )
    dest_group.add_argument(
        "--update-committed-records",
        action="store_true",
        help="Explicitly update committed measurement records in docs/measurements/.",
    )
    parser.add_argument(
        "--verify",
        "--fail-on-error",
        action="store_true",
        dest="fail_on_error",
        help="Verify feasibility: fail with non-zero exit code if any invocation fails.",
    )
    args = parser.parse_args()

    if args.update_committed_records:
        output_dir = os.path.join(REPO_ROOT, "docs", "measurements")
        equipment = FIXED_EQUIPMENT
    elif args.output_dir:
        output_dir = os.path.abspath(args.output_dir)
        equipment = detect_equipment()
    else:
        parser.error("Output destination must be specified: use --output-dir <DIR> or --update-committed-records")

    os.makedirs(output_dir, exist_ok=True)
    metadata = build_metadata(equipment)

    print("=== Stage 5: Benchmarking Representative & Near-Limit Workloads ===")
    print(f"Output directory: {output_dir}")
    print(f"Equipment: {equipment['cpu']} | {equipment['os']}")
    print(f"Fail on error (verification mode): {args.fail_on_error}")

    total_failures = 0
    total_successes = 0

    with tempfile.TemporaryDirectory() as tmp_dir:
        bin_path = compile_test_runner(tmp_dir)
        print(f"Compiled test runner: {bin_path}")

        # 1. Representative Workloads across Concurrencies c = 1, 2, 4, 8, 16
        concurrencies = [1, 2, 4, 8, 16]
        workloads = [
            ("min_64b", 64),
            ("typical_1kib", 1024),
        ]

        for c in concurrencies:
            bench_results = []
            for name, size in workloads:
                res = benchmark_concurrency(bin_path, size, concurrency=c, samples=60)
                res["workload"] = name
                bench_results.append(res)
                total_failures += res["failed_samples"]
                total_successes += res["successful_samples"]
                status_fail = f" | failures={res['failed_samples']}" if res["failed_samples"] > 0 else ""
                print(f"c={c:2d} | {name:12s} | p50={res['invocation_latency_ms']['p50']:5.2f}ms | p95={res['invocation_latency_ms']['p95']:5.2f}ms | {res['throughput_rps']:7.1f} rps{status_fail}")

            record = {
                "metadata": metadata,
                "concurrency": c,
                "results": bench_results,
            }
            out_file = os.path.join(output_dir, f"stage5-representative-c{c}.json")
            with open(out_file, "w", encoding="utf-8") as f:
                json.dump(record, f, indent=2)
            print(f"Saved: {out_file}")

        # 2. Near-limit payload transfer workloads (Sync 1MiB, Async 512KiB)
        # NOTE: Auxiliary microbenchmark for payload pipe transfer baseline.
        # Excludes herald queue and HTTP network stack.
        print("\n=== Benchmarking Near-Limit Payload Transfer Workloads (Auxiliary Microbenchmark) ===")
        limits_results = []
        limit_cases = [
            ("async_limit_512kib", 512 * 1024, 4),
            ("async_limit_512kib", 512 * 1024, 16),
            ("sync_limit_1mib", 1024 * 1024, 4),
            ("sync_limit_1mib", 1024 * 1024, 16),
        ]
        for name, size, c in limit_cases:
            res = benchmark_concurrency(bin_path, size, concurrency=c, samples=40)
            res["workload"] = name
            limits_results.append(res)
            total_failures += res["failed_samples"]
            total_successes += res["successful_samples"]
            status_fail = f" | failures={res['failed_samples']}" if res["failed_samples"] > 0 else ""
            print(f"limit | c={c:2d} | {name:18s} | p50={res['invocation_latency_ms']['p50']:6.2f}ms | p95={res['invocation_latency_ms']['p95']:6.2f}ms | {res['throughput_rps']:6.1f} rps{status_fail}")

        limits_record = {
            "metadata": metadata,
            "results": limits_results,
        }
        limits_file = os.path.join(output_dir, "stage5-limits.json")
        with open(limits_file, "w", encoding="utf-8") as f:
            json.dump(limits_record, f, indent=2)
        print(f"Saved: {limits_file}")

        # 3. Worst-case memory calculations
        mem_cases = calculate_memory_worst_cases()
        mem_file = os.path.join(output_dir, "stage5-memory.jsonl")
        with open(mem_file, "w", encoding="utf-8") as f:
            for case in mem_cases:
                f.write(json.dumps(case) + "\n")
        print(f"Saved: {mem_file}")

        print(f"\nStage 5 Benchmark Summary: total_successes={total_successes}, total_failures={total_failures}")

        if total_failures > 0:
            print(f"\n[ERROR] Benchmark encountered {total_failures} invocation failure(s).", file=sys.stderr)
            if args.fail_on_error or total_successes == 0:
                print("Verification failed: non-zero exit due to invocation failure(s).", file=sys.stderr)
                sys.exit(1)
        elif total_successes == 0:
            print("[ERROR] Benchmark completed with 0 successful invocations.", file=sys.stderr)
            sys.exit(1)

        print("Stage 5 Benchmark Completed Successfully.")

if __name__ == "__main__":
    main()
