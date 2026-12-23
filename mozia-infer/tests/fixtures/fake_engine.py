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
assert directory == args.config_file.parent
assert "verify" not in settings["server"]
print("mock engine")
print("diagnostic", file=sys.stderr)
time.sleep(args.delay)
if os.getenv("MOZIA_TEST_MODE") != "skip":
    summary = {"successes": {"count": 1}}
    (directory / "summary_lifecycle_metrics.json").write_text(
        json.dumps(summary), encoding="utf-8"
    )
