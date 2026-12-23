"""Build the external engine's YAML and invoke its installed CLI."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import yaml

from ..config import ConfigError, ExecutionConfig, MoziaConfig, merge_config
from ..validation import validate_summary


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


def build_config(config: MoziaConfig, name: str, directory: Path) -> dict:
    target = config.target
    base = {
        "api": {"type": target.api_type, "streaming": True},
        "server": {"type": target.server_type, "base_url": target.base_url},
        "report": {"request_lifecycle": {"summary": True, "per_stage": True}},
    }
    if target.model:
        base["server"]["model_name"] = target.model
    if target.tokenizer:
        base["tokenizer"] = {"pretrained_model_name_or_path": target.tokenizer}
    merged = merge_config(base, config.tests[name].inference_perf)
    for section, key in (("storage", "local_storage"), ("report", "request_lifecycle")):
        parent = merged.setdefault(section, {})
        if not isinstance(parent, dict) or not isinstance(
            parent.setdefault(key, {}), dict
        ):
            raise ConfigError(f"{section}.{key} must be a mapping")
    merged["storage"]["local_storage"]["path"] = str(directory)
    return merged


def execute(config: MoziaConfig, name: str, directory: Path, cwd: Path) -> dict:
    settings = build_config(config, name, directory)
    config_file = directory / "inference-perf.yaml"
    config_file.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    execution = config.execution
    command = engine_command(execution, cwd)
    command.extend(["--config_file", str(config_file), *execution.extra_args])
    stdout = directory / "stdout.log"
    stderr = directory / "stderr.log"
    result = {
        "command": tuple(command),
        "stdout_file": str(stdout),
        "stderr_file": str(stderr),
    }
    try:
        with stdout.open("wb") as out, stderr.open("wb") as err:
            process = subprocess.run(
                command,
                cwd=cwd,
                env={**os.environ, **execution.env},
                timeout=execution.timeout_seconds,
                stdout=out,
                stderr=err,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return result | {
            "status": "timeout",
            "error": f"timeout after {execution.timeout_seconds}s",
        }
    result["return_code"] = process.returncode
    error = None
    if process.returncode:
        error = f"inference-perf exited with code {process.returncode} (see stderr.log)"
    elif settings["report"]["request_lifecycle"].get("summary", True):
        prefix = settings["storage"]["local_storage"].get("report_file_prefix") or ""
        error = validate_summary(directory / f"{prefix}summary_lifecycle_metrics.json")
    return result | {"status": "failed" if error else "passed", "error": error}
