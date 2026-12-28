"""Build the external engine's YAML and invoke its installed CLI."""

import os
import shlex
import shutil
from ...infrastructure.process import launch as _launch
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from ...infrastructure.artifacts import clean_file, secrets, write_json
from ...core.models import ConfigError, ExecutionConfig, MoziaConfig
from ...core.settings import merge_config, redact
from ...core.results import ErrorType, Status, failure
from ...core.distributions import fixed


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


def build_config(config: MoziaConfig, name: str, directory: Path, plan=None, *, report_options) -> dict:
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
    base["report"].update(report_options)
    if (name == 'matrix' and plan) or (name == 'soak' and test.options.get('continuous')):
        base['report']['request_lifecycle'].update(
            per_request=True, per_request_fields=dict(request=False, response=False, info=False,
                                                      response_chunks=False, computed_metrics=True))
    if "type" in test.inference_perf.get("data", {}):
        base["data"] = {}
    merged = merge_config(base, plan or {})
    merged = merge_config(merged, test.inference_perf)
    if name == 'capacity' and 'sweep' in merged['load']:
        if plan and 'stages' in plan.get('load', {}):
            merged['load'].pop('sweep')
        elif target.server_type != 'mock' and merged['data'].get('type') == 'random':
            sweep = merged['load']['sweep']
            pool = max(sweep['num_requests'], min(1000000, sweep['num_requests'] * sweep.get('stage_duration', 180)))
            for key in ('input_distribution', 'output_distribution'):
                distribution = merged['data'].get(key)
                if distribution is not None:
                    distribution.setdefault('total_count', pool + 1)
        if 'goodput' in test.inference_perf.get('report', {}):
            merged['report']['goodput'] = test.inference_perf['report']['goodput']
    if target.server_type == "mock":
        merged["data"] = {"type": "mock"}
    merged.setdefault("storage", {}).setdefault("local_storage", {})["path"] = str(
        directory
    )
    return merged




def invoke(config, folder, cwd, settings, timeout, storage):
    config_file = folder / "inference-perf.yaml"
    config_file.write_text(
        yaml.safe_dump(redact(settings), sort_keys=False), encoding="utf-8"
    )
    write_json(storage / "settings.json", redact(settings))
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
    return result
