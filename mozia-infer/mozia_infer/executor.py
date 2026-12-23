from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import yaml

from .config import ConfigError, MoziaConfig, load_config, render_config
from .config.model import TestConfig


@dataclass(frozen=True)
class TestRunResult:
    test_type: str
    status: str
    command: tuple[str, ...]
    output_directory: str
    return_code: int | None
    duration_seconds: float
    stdout_file: str
    stderr_file: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"command": list(self.command)}


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _inference_perf_config(config: MoziaConfig, test: TestConfig, run_directory: Path) -> dict[str, Any]:
    base: dict[str, Any] = {
        "api": {"type": config.target.api_type, "streaming": True},
        "server": {
            "type": config.target.server_type,
            "model_name": config.target.model,
            "base_url": config.target.base_url,
            "verify": config.target.verify_tls,
        },
        "report": {"request_lifecycle": {"summary": True, "per_stage": True}},
        "storage": {"local_storage": {"path": str(run_directory)}},
    }
    return _deep_merge(base, test.inference_perf)


def _command(config: MoziaConfig, generated_config: Path) -> tuple[str, ...]:
    parts = tuple(part.strip("\'\"") for part in shlex.split(config.execution.inference_perf_command, posix=False))
    if not parts:
        raise ConfigError("execution.inference_perf_command is empty")
    extras = tuple(config.execution.extra_args)
    if Path(parts[0]).name.lower() in {"python", "python.exe", "python3", "python3.exe"}:
        return parts + extras
    return parts + ("--config_file", str(generated_config), *extras)


def run_test(config_path: str | Path, test_type: str, *, timestamp: str | None = None) -> TestRunResult:
    config = load_config(config_path)
    if test_type not in config.tests:
        raise ConfigError(f"unknown test type {test_type!r}, expected one of {', '.join(config.tests)}")
    test = config.tests[test_type]
    if not test.enabled:
        raise ConfigError(f"test type {test_type!r} is disabled in the configuration")
    stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    output_directory = Path(config.output.directory.replace("{timestamp}", stamp)) / test_type
    if not output_directory.is_absolute():
        output_directory = Path(config_path).resolve().parent / output_directory
    output_directory.mkdir(parents=True, exist_ok=True)
    generated_config = output_directory / "inference-perf.yaml"
    generated_config.write_text(yaml.safe_dump(_inference_perf_config(config, test, output_directory), sort_keys=False), encoding="utf-8")
    stdout_file, stderr_file = output_directory / "stdout.log", output_directory / "stderr.log"
    command = _command(config, generated_config)
    env = os.environ.copy()
    env.update(config.execution.env)
    source_root = Path(__file__).resolve().parents[2] / "inference-perf"
    if (source_root / "inference_perf").is_dir():
        env["PYTHONPATH"] = str(source_root) + os.pathsep + env.get("PYTHONPATH", "")
    started = datetime.now().timestamp()
    return_code: int | None = None
    error: str | None = None
    status = "failed"
    try:
        with stdout_file.open("w", encoding="utf-8") as stdout, stderr_file.open("w", encoding="utf-8") as stderr:
            process = subprocess.run(command, cwd=source_root if source_root.is_dir() else None, env=env, stdout=stdout, stderr=stderr, timeout=config.execution.timeout_seconds, check=False)
            return_code = process.returncode
            status = "passed" if return_code == 0 else "failed"
    except FileNotFoundError as exc:
        error = str(exc)
    except subprocess.TimeoutExpired:
        status, error = "timeout", f"test exceeded timeout of {config.execution.timeout_seconds} seconds"
    result = TestRunResult(test_type, status, command, str(output_directory), return_code, datetime.now().timestamp() - started, str(stdout_file), str(stderr_file), error)
    (output_directory / "run-summary.json").write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run_tests(config_path: str | Path, selected: list[str] | None = None, *, timestamp: str | None = None) -> list[TestRunResult]:
    config = load_config(config_path)
    names = selected or [name for name, test in config.tests.items() if test.enabled]
    return [run_test(config_path, name, timestamp=timestamp) for name in names]
