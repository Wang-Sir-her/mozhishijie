"""Build the external engine's YAML and invoke its installed CLI."""

import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from ..artifacts import clean_file, secrets, write_json
from ..config import ConfigError, ExecutionConfig, MoziaConfig, merge_config, redact
from ..registry import PERFORMANCE_TESTS
from ..results import ErrorType, Status, failure
from ..validation import validate_reports
from .common import fixed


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


def plans(config, name, cwd, root):
    test = config.tests[name]
    options = test.options
    native = test.inference_perf
    if "stages" in native.get("load", {}):
        yield {"native": True}, {}
        return
    yield from PERFORMANCE_TESTS[name].build_plans(config, options, cwd, root)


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
            "input_distribution": fixed(128),
            "output_distribution": fixed(32),
        },
        "report": {"request_lifecycle": {"summary": True, "per_stage": True}},
    }
    if target.model:
        base["server"]["model_name"] = target.model
    if target.api_key:
        base["server"]["api_key"] = target.api_key
    if target.tokenizer:
        base["tokenizer"] = {"pretrained_model_name_or_path": target.tokenizer}
    base["report"].update(PERFORMANCE_TESTS[name].report_options(test.options))
    if name == 'matrix' and plan:
        base['report']['request_lifecycle'].update(
            per_request=True, per_request_fields=dict(request=False, response=False, info=False,
                                                      response_chunks=False, computed_metrics=True))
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


def _case(config, name, folder, cwd, plan, timeout, storage=None):
    storage = storage or folder
    settings = build_config(config, name, storage, plan)
    config_file = folder / "inference-perf.yaml"
    config_file.write_text(
        yaml.safe_dump(redact(settings), sort_keys=False), encoding="utf-8"
    )
    execution = config.execution
    command = engine_command(execution, cwd)
    stdout, stderr = storage / "stdout.log", storage / "stderr.log"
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
        return result | failure(ErrorType.TIMEOUT, "test timeout")
    finally:
        hidden = secrets(config)
        for item in storage.rglob("*"):
            if (
                item.is_file()
                and not item.is_symlink()
                and item.suffix in {".json", ".yaml", ".log", ".jsonl"}
            ):
                clean_file(item, hidden)
    result["return_code"] = code
    if code:
        return result | failure(
            ErrorType.EXECUTION,
            f"inference-perf exited with code {code} (see stderr.log)",
        )
    strategy = PERFORMANCE_TESTS[name]
    try:
        metrics = validate_reports(storage, settings, strategy.require_goodput)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
    ) as exc:
        return result | failure(
            ErrorType.VALIDATION, f"invalid performance report: {exc}"
        )
    passed = strategy.meets_threshold(metrics, config.tests[name].options)
    result.update(metrics=metrics, meets_threshold=passed, status=Status.PASSED.value)
    if not passed:
        result.update(failure(ErrorType.THRESHOLD, "performance threshold not met"))
    return result


def _remove_details(folder):
    for pattern in ('*per_request_lifecycle_metrics.json', '*per_session_lifecycle_metrics.json',
                    '*raw_time_series*.json'):
        for item in folder.glob(pattern):
            item.unlink()


def execute(config: MoziaConfig, name: str, directory: Path, cwd: Path) -> dict:
    options = config.tests[name].options
    cases = list(plans(config, name, cwd, directory))
    strategy = PERFORMANCE_TESTS[name]
    if not cases:
        raise ConfigError(f"{name} produced no workload cases")
    records = []
    deadline = time.monotonic() + config.execution.timeout_seconds
    summary = {"cases": records, "planned": len(cases)}
    matrix = name == 'matrix' and 'native' not in cases[0][0]
    cleanup = []
    for index, (params, plan) in enumerate(cases, 1):
        folder = directory if len(cases) == 1 else directory / f"case-{index:04d}"
        folder.mkdir(exist_ok=True)
        storage = directory / 'raw' / f'case-{index:04d}' if matrix else folder
        storage.mkdir(mode=0o700, parents=True, exist_ok=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            details = failure(ErrorType.TIMEOUT, "test deadline exceeded")
        else:
            details = _case(config, name, folder, cwd, plan, remaining, storage)
        record = {"parameters": params, "folder": folder.name, **details}
        records.append(record)
        write_json(folder / "case-result.json", record)
        write_json(directory / "performance-summary.json", summary)
        if details["status"] == Status.PASSED:
            if not config.output.keep_raw:
                cleanup.append(storage)
            continue
        if details["status"] == Status.TIMEOUT or not strategy.continue_after_failure(
            record
        ):
            break
    failed = next((r for r in records if r["status"] != Status.PASSED), None)
    if records[-1]["status"] == Status.TIMEOUT:
        failed = records[-1]
    failed = strategy.evaluate(config, options, summary, failed)
    summary["status"] = failed["status"] if failed else Status.PASSED.value
    if failed:
        summary["error"] = failed["error"]
        summary["category"] = failed["category"]
    write_json(directory / "performance-summary.json", summary)
    if matrix:
        from ..reports.native_matrix import export_matrix

        export_matrix(directory, config, cases, records)
    for folder in cleanup:
        _remove_details(folder)
    focus = (
        (records[-1] | failed)
        if failed
        else next(r for r in reversed(records) if r["status"] == Status.PASSED)
    )
    details = {
        key: focus[key]
        for key in (
            "command",
            "stdout_file",
            "stderr_file",
            "return_code",
            "error",
            "category",
        )
        if key in focus
    }
    return {"status": summary["status"], **details}
