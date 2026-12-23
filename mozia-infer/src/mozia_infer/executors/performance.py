"""Build the external engine's YAML and invoke its installed CLI."""

import csv
import math
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from itertools import product
from pathlib import Path

import yaml

from ..artifacts import clean_file, secrets, write_json
from ..config import ConfigError, ExecutionConfig, MoziaConfig, merge_config, redact
from ..validation import validate_reports
from .acceptance import Client


def engine_command(execution: ExecutionConfig, cwd: Path) -> list[str]:
    raw = execution.inference_perf_command.strip()
    try:
        parts = shlex.split(raw, posix=os.name != "nt")
    except ValueError as exc:
        raise ConfigError(f"invalid inference_perf_command: {exc}") from exc
    if os.name == "nt":
        parts = [part.strip("'\"") for part in parts]
    if not parts or not parts[0]:
        raise ConfigError("empty inference_perf_command")
    program = parts[0]
    if os.path.dirname(program):
        program = str(cwd / program)
    executable = shutil.which(program, path=execution.env.get("PATH"))
    if not executable:
        raise FileNotFoundError(f"command not found: {program}")
    return [str(Path(executable).absolute()), *parts[1:]]


def _trace(config, options, cwd, dest):
    path = cwd / options["file"]
    start = None
    previous = None
    count = 0
    with (
        path.open(encoding="utf-8-sig", newline="") as src,
        dest.open("w", encoding="utf-8", newline="") as out,
    ):
        writer = csv.writer(out)
        writer.writerow(["TIMESTAMP", "ContextTokens", "GeneratedTokens"])
        for index, row in enumerate(csv.reader(src), 1):
            if index == 1 and row and row[0].lower() == "timestamp":
                if [field.lower() for field in row] != [
                    "timestamp",
                    "contexttokens",
                    "generatedtokens",
                ]:
                    raise ConfigError(
                        "expected TIMESTAMP,ContextTokens,GeneratedTokens header"
                    )
                continue
            try:
                timestamp, input_len, output_len = row
                instant = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if instant.tzinfo:
                    instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
                inputs, outputs = int(input_len), int(output_len)
                if min(inputs, outputs) < 1 or (previous and instant < previous):
                    raise ValueError
                if (
                    config.target.context_length
                    and inputs + outputs > config.target.context_length
                ):
                    raise ValueError
            except (ValueError, OverflowError) as exc:
                raise ConfigError(f"invalid trace row {index}") from exc
            start = start or instant
            previous = instant
            offset = (instant - start) / options.get("speed", 1)
            if "interval_ms" in options:
                offset = timedelta(milliseconds=count * options["interval_ms"])
            writer.writerow(
                [(start + offset).strftime("%Y-%m-%d %H:%M:%S.%f"), inputs, outputs]
            )
            count += 1
    if not count:
        raise ConfigError("empty trace")
    return count, math.floor(offset.total_seconds()) + 1


def _fixed(length):
    return {"type": "fixed", "min": length, "max": length, "mean": length, "std_dev": 0}


def _concurrent(level, options):
    return {
        "type": "concurrent",
        "stages": [
            {
                "concurrency_level": level,
                "num_requests": options.get("requests", max(8, level)),
            }
        ],
    }


def _constant(rate, seconds):
    return {"type": "constant", "stages": [{"rate": rate, "duration": seconds}]}


def plans(config, name, cwd, root):
    test = config.tests[name]
    options = test.options
    native = test.inference_perf
    if "stages" in native.get("load", {}):
        yield {"native": True}, {}
        return
    if name == "matrix":
        for inputs, outputs, level in product(
            options.get("input_tokens", [128]),
            options.get("output_tokens", [32]),
            options.get("concurrency", [1]),
        ):
            data = {
                "type": "random",
                "input_distribution": _fixed(inputs),
                "output_distribution": _fixed(outputs),
            }
            yield (
                {
                    "input_tokens": inputs,
                    "output_tokens": outputs,
                    "concurrency": level,
                },
                {"load": _concurrent(level, options), "data": data},
            )
    elif name == "capacity" and "concurrency" in options:
        for level in options["concurrency"]:
            yield {"concurrency": level}, {"load": _concurrent(level, options)}
    elif name in {"capacity", "stress"}:
        for rate in options.get("rates", [1, 2] if name == "capacity" else [1, 2, 4]):
            yield {"rate": rate}, {"load": _constant(rate, options.get("seconds", 10))}
    elif name == "soak":
        remaining = options.get("seconds", 60)
        while remaining:
            seconds = min(remaining, options.get("window_seconds", 30))
            yield (
                {"seconds": seconds, "rate": options.get("rate", 1)},
                {"load": _constant(options.get("rate", 1), seconds)},
            )
            remaining -= seconds
    elif name == "replay":
        if "file" not in options:
            raise ConfigError("replay requires options.file or native trace stages")
        trace_file = root / "trace.csv"
        count, duration = _trace(config, options, cwd, trace_file)
        trace = {"file": str(trace_file), "format": "AzurePublicDataset"}
        load = {
            "type": "trace_replay",
            "trace": trace,
            "stages": [{"duration": duration, "rate": count / duration}],
        }
        yield (
            {"rows": count, "seconds": duration},
            {"load": load, "data": {"type": "random", "trace": trace}},
        )


def build_config(config: MoziaConfig, name: str, directory: Path, plan=None) -> dict:
    target = config.target
    test = config.tests[name]
    base = {
        "api": {"type": target.api_type, "streaming": True},
        "server": {
            "type": target.server_type,
            "base_url": target.base_url.rstrip("/").removesuffix("/v1"),
        },
        "load": {"num_workers": 1},
        "data": {
            "type": "random",
            "input_distribution": _fixed(128),
            "output_distribution": _fixed(32),
        },
        "report": {"request_lifecycle": {"summary": True, "per_stage": True}},
    }
    if target.model:
        base["server"]["model_name"] = target.model
    if target.api_key:
        base["server"]["api_key"] = target.api_key
    if target.tokenizer:
        base["tokenizer"] = {"pretrained_model_name_or_path": target.tokenizer}
    if name == "capacity":
        base["report"]["goodput"] = {
            "constraints": test.options.get("slo", {"ttft": 2.0, "tpot": 0.1})
        }
    if "type" in test.inference_perf.get("data", {}):
        base["data"] = {}
    merged = merge_config(base, plan or {})
    merged = merge_config(merged, test.inference_perf)
    if target.server_type == "mock":
        merged["data"] = {"type": "mock"}
    merged.setdefault("storage", {}).setdefault("local_storage", {})["path"] = str(
        directory
    )
    return merged


def _launch(command, cwd, env, timeout, stdout, stderr):
    with stdout.open("wb") as out, stderr.open("wb") as err:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=out,
            stderr=err,
            start_new_session=os.name == "posix",
        )
        try:
            return process.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                )
                process.kill()
            process.wait()
            raise


def _case(config, name, folder, cwd, plan, timeout):
    settings = build_config(config, name, folder, plan)
    config_file = folder / "inference-perf.yaml"
    config_file.write_text(
        yaml.safe_dump(redact(settings), sort_keys=False), encoding="utf-8"
    )
    execution = config.execution
    command = engine_command(execution, cwd)
    stdout, stderr = folder / "stdout.log", folder / "stderr.log"
    result = {
        "command": (command[0], "--config_file", str(config_file)),
        "stdout_file": str(stdout),
        "stderr_file": str(stderr),
    }
    try:
        with tempfile.TemporaryDirectory() as temp:
            private = Path(temp) / "engine.yaml"
            private.write_text(
                yaml.safe_dump(settings, sort_keys=False), encoding="utf-8"
            )
            command.extend(["--config_file", str(private), *execution.extra_args])
            code = _launch(
                command, cwd, {**os.environ, **execution.env}, timeout, stdout, stderr
            )
    except subprocess.TimeoutExpired:
        return result | {"status": "timeout", "error": "test timeout"}
    finally:
        hidden = secrets(config)
        for item in folder.rglob("*"):
            if (
                item.is_file()
                and not item.is_symlink()
                and item.suffix in {".json", ".yaml", ".log", ".jsonl"}
            ):
                clean_file(item, hidden)
    result["return_code"] = code
    if code:
        return result | {
            "status": "failed",
            "error": f"inference-perf exited with code {code} (see stderr.log)",
        }
    try:
        metrics = validate_reports(folder, settings, name == "capacity")
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
    ) as exc:
        return result | {
            "status": "failed",
            "error": f"invalid performance report: {exc}",
        }
    options = config.tests[name].options
    passed = metrics["successes"] > 0 and metrics["error_rate"] <= options.get(
        "max_error_rate", 0.01
    )
    if name == "capacity":
        passed = passed and metrics.get("attainment", 0) >= options.get(
            "min_attainment", 0.99
        )
    result.update(
        metrics=metrics, meets_threshold=passed, status="passed" if passed else "failed"
    )
    if not passed:
        result["error"] = "performance threshold not met"
    if not config.output.keep_raw and passed:
        for pattern in (
            "*per_request_lifecycle_metrics.json",
            "*per_session_lifecycle_metrics.json",
            "*raw_time_series*.json",
        ):
            for item in folder.glob(pattern):
                item.unlink()
    return result


def _recover(config, seconds):
    deadline = time.monotonic() + seconds
    while True:
        try:
            client = Client(
                config.target, min(5, max(0.01, deadline - time.monotonic()))
            )
            if not client.model:
                client.models()
            client.chat()
            return True
        except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError):
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(1, max(0, deadline - time.monotonic())))


def execute(config: MoziaConfig, name: str, directory: Path, cwd: Path) -> dict:
    options = config.tests[name].options
    cases = list(plans(config, name, cwd, directory))
    records = []
    deadline = time.monotonic() + config.execution.timeout_seconds
    summary = {"cases": records, "planned": len(cases)}
    for index, (params, plan) in enumerate(cases, 1):
        folder = directory if len(cases) == 1 else directory / f"case-{index:04d}"
        folder.mkdir(exist_ok=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            details = {"status": "timeout", "error": "test deadline exceeded"}
        else:
            details = _case(config, name, folder, cwd, plan, remaining)
        record = {"parameters": params, "folder": folder.name, **details}
        records.append(record)
        write_json(folder / "case-result.json", record)
        write_json(directory / "performance-summary.json", summary)
        if details["status"] == "passed":
            continue
        if details["status"] == "timeout" or not (
            name == "matrix" or (name == "capacity" and details.get("metrics"))
        ):
            break
    failed = next((r for r in records if r["status"] != "passed"), None)
    if records[-1]["status"] == "timeout":
        failed = records[-1]
    if name == "capacity":
        feasible = [r["parameters"] for r in records if r.get("meets_threshold")]
        summary["qualified_levels"] = feasible
        summary["max_qualified"] = max(
            feasible, key=lambda x: x.get("rate", x.get("concurrency", 0)), default=None
        )
        if failed and not records[-1].get("metrics"):
            failed = records[-1]
        elif feasible:
            failed = None
    if (
        name == "stress"
        and config.execution.probe_target
        and config.target.server_type != "mock"
    ):
        summary["recovered"] = _recover(config, options.get("recovery_seconds", 10))
        if not summary["recovered"]:
            failed = failed or {
                "status": "failed",
                "error": "service did not recover after stress",
            }
    if name == "replay" and not failed:
        expected = records[0]["parameters"].get("rows")
        if expected and records[0]["metrics"]["requests"] != expected:
            failed = {
                "status": "failed",
                "error": "replayed request count differs from trace",
            }
    if name == "soak" and not failed:
        drift = {}
        for key in ("requests_per_sec", "latency", "ttft", "tpot"):
            baseline = records[0]["metrics"].get(key)
            if baseline:
                drift[key] = max(abs(r["metrics"][key] / baseline - 1) for r in records)
        summary["max_relative_drift"] = drift
        if any(change > options.get("max_drift", 1) for change in drift.values()):
            failed = {"status": "failed", "error": "soak drift exceeds threshold"}
    summary["status"] = failed["status"] if failed else "passed"
    if failed:
        summary["error"] = failed["error"]
    write_json(directory / "performance-summary.json", summary)
    focus = (
        (records[-1] | failed)
        if failed
        else next(r for r in reversed(records) if r["status"] == "passed")
    )
    details = {
        key: focus[key]
        for key in ("command", "stdout_file", "stderr_file", "return_code", "error")
        if key in focus
    }
    return {"status": summary["status"], **details}
