#!/usr/bin/env python3
"""Check the Stage 4 NDJSON accepted by the pinned Argus receiver."""

import json
import sys
from collections import Counter
from pathlib import Path


def check(path):
    output = path.read_text(encoding="utf-8")
    *lines, verdict = output.strip().splitlines()
    assert verdict == "0", f"{path}: integration test returned {verdict}"
    for forbidden in (
        "PRIVATE_", "sigil1.", "private-secret-file", "private-url",
        "192.0.2.17", "198.51.100.1", "ffffffffffffffffffffffffffffffff",
    ):
        assert forbidden not in output, f"{path}: emitted {forbidden}"

    records = [json.loads(line) for line in lines if line]
    assert all(record["component"] == "sigil-summon-functions" for record in records)
    assert all("trace_id" not in record for record in records)
    logs = [record for record in records if "msg" in record]
    app_logs = [log for log in logs if log["fields"].get("stream") == "app"]
    app_json = [log for log in app_logs if log["msg"].startswith("{")]
    assert len(app_json) == 3
    for log in app_json:
        assert json.loads(log["msg"]) == {
            "component": "another-service", "level": "error", "msg": "sample",
        }
        assert log["level"] == "INFO"
    assert [len(log["msg"].encode()) for log in app_logs if log["fields"]["invocation_id"] == "long"] == [4096] * 16
    assert {log["msg"] for log in logs} >= {
        "function_registered", "function_activated", "invocation_started",
        "invocation_finished", "rejected",
    }
    finished = {log["fields"]["invocation_id"]: log["fields"] for log in logs if log["msg"] == "invocation_finished"}
    assert finished["timeout"]["reason"] == "timeout"
    assert finished["oom"]["reason"] == "oom"
    assert finished["long"]["dropped_bytes"] == 4113

    samples = [record for record in records if "labels" in record]
    permitted = {
        "component": {"sigil-summon-functions"},
        "entry": {"http", "queue", "schedule"},
        "result": {"success", "error", "timeout", "oom", "rejected"},
        "reason": {"unauthenticated", "forbidden", "not_found", "payload_too_large", "function_limit", "node_limit", "invalid_request"},
        "le": {"0.015625", "0.0625", "0.125", "0.5", "1.0", "5.0", "30.0", "60.0", "+Inf"},
    }
    for sample in samples:
        for name, value in sample["labels"].items():
            assert name in permitted and value in permitted[name], (name, value)
    names = Counter(sample["name"] for sample in samples)
    assert names.keys() >= {
        "summon_invocations_total", "summon_concurrency", "summon_rejected_total",
        "summon_telemetry_dropped_total", "summon_app_log_dropped_bytes_total",
        *(f"summon_{kind}_seconds_{suffix}" for kind in ("invocation", "cold_start") for suffix in ("count", "sum", "bucket")),
    }
    assert [sample["value"] for sample in samples if sample["name"] == "summon_telemetry_dropped_total"] == [0, 6]
    assert [sample["value"] for sample in samples if sample["name"] == "summon_app_log_dropped_bytes_total"] == [4113]
    assert [sample["value"] for sample in samples if sample["name"] == "summon_invocation_seconds_count"] == [5, 2]
    assert [sample["value"] for sample in samples if sample["name"] == "summon_cold_start_seconds_count"] == [4, 2]
    return records


if __name__ == "__main__":
    evaluator, native = map(Path, sys.argv[1:])
    assert check(evaluator) == check(native)
    print("Stage 4 observation and real Argus TCP receiver passed in evaluator and native.")
