"""A process with the inference-perf CLI contract for offline tests."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import yaml

parser = argparse.ArgumentParser()
parser.add_argument("--config_file", required=True, type=Path)
parser.add_argument("--delay", type=float, default=0)
args = parser.parse_args()
settings = yaml.safe_load(args.config_file.read_text(encoding="utf-8"))
directory = Path(settings["storage"]["local_storage"]["path"])
assert directory.is_dir() and directory != args.config_file.parent
assert "verify" not in settings["server"]
print("mock engine")
print("diagnostic", file=sys.stderr)
time.sleep(args.delay)
mode = os.getenv("MOZIA_TEST_MODE")
if settings["server"].get("api_key"):
    print(settings["server"]["api_key"], file=sys.stderr)
if mode != "skip":
    bad = mode == "failure" and settings["load"]["stages"][0].get("rate", 0) >= 2
    latency = {
        name: {"mean": 0.2}
        for name in (
            "request_latency",
            "time_to_first_token",
            "time_per_output_token",
            "inter_token_latency",
        )
    }
    total = (
        len((directory / "trace.csv").read_text().splitlines()) - 1
        if (directory / "trace.csv").exists()
        else 1
    )
    summary = {
        "benchmark_time_seconds": 1,
        "load_summary": {"count": total},
        "successes": {
            "count": total - int(bad),
            "throughput": {"requests_per_sec": 1, "output_tokens_per_sec": 4},
            "latency": latency,
            "goodput_metrics": {"good_requests": 1, "request_goodput": 1},
        },
        "failures": {"count": int(bad)},
    }
    for name in ("summary", "stage_0"):
        if mode == "corrupt" and name == "stage_0":
            summary["successes"]["count"] = 3
        (directory / f"{name}_lifecycle_metrics.json").write_text(
            json.dumps(summary), encoding="utf-8"
        )
    entries = []
    if mode == 'computed':
        entries.append({'computed_metrics': {
            'input_tokens': 128, 'output_tokens': 4, 'tpot_output_tokens': 4,
            'request_latency': 0.2, 'time_to_first_token': 0.14,
            'time_per_output_token': 0.02, 'inter_token_latencies': [0.018, 0.02, 0.022],
        }})
    (directory / "per_request_lifecycle_metrics.json").write_text(
        json.dumps(entries), encoding="utf-8"
    )
