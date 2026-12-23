from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from http.client import HTTPException
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from .artifacts import result_directory
from .config import ConfigError, MoziaConfig, load_config
from .executors.acceptance import Client
from .executors.performance import build_config, engine_command, plans


@dataclass(frozen=True)
class EnvironmentCheck:
    name: str
    status: str
    message: str
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EnvironmentReport:
    checks: tuple[EnvironmentCheck, ...]

    @property
    def failed(self) -> bool:
        return any(check.status == "fail" and check.required for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": not self.failed,
            "checks": [check.to_dict() for check in self.checks],
        }


def _pass(name: str, message: str, required: bool = True) -> EnvironmentCheck:
    return EnvironmentCheck(name, "pass", message, required)


def _warning(name: str, message: str, required: bool = False) -> EnvironmentCheck:
    return EnvironmentCheck(name, "warning", message, required)


def _fail(name: str, message: str, required: bool = True) -> EnvironmentCheck:
    return EnvironmentCheck(name, "fail", message, required)


def _check_python() -> EnvironmentCheck:
    version = platform.python_version()
    if sys.version_info < (3, 10):  # noqa: UP036 - report an unsupported source install
        return _fail(
            "python", f"Python {version} found, but Python >= 3.10 is required"
        )
    return _pass(
        "python", f"Python {version} on {platform.system()} {platform.machine()}"
    )


def _resources(config):
    system = platform.system()
    label = f"{system} {platform.release()} {platform.machine()}, CPU: {os.cpu_count()}"
    if hasattr(os, "sysconf"):
        label += f", RAM: {os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') // 2**20} MiB"
    yield (_fail if config.execution.require_linux and system != "Linux" else _pass)(
        "platform", label
    )
    yield _pass("python-dependency", f"PyYAML {version('PyYAML')}")
    for cmd in (
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader",
        ],
        [
            "rocm-smi",
            "--showproductname",
            "--showmeminfo",
            "vram",
            "--showdriverversion",
        ],
    ):
        try:
            info = subprocess.run(
                cmd,
                capture_output=True,
                timeout=5,
                check=True,
                text=True,
                errors="replace",
            )
            if info.stdout.strip() and "no devices" not in info.stdout.lower():
                yield _pass("gpu", cmd[0] + " " + info.stdout.strip())
                if cmd[0] == "nvidia-smi":
                    banner = subprocess.run(
                        [cmd[0]],
                        check=False,
                        capture_output=True,
                        timeout=5,
                        text=True,
                        errors="replace",
                    )
                    for line in banner.stdout.splitlines():
                        if "CUDA Version" in line:
                            yield _pass("cuda", line.strip())
                return
        except (OSError, subprocess.SubprocessError):
            continue
    yield (_fail if config.execution.require_gpu else _warning)(
        "gpu", "GPU information unavailable"
    )


def _engine(config, path, names):
    cwd = path.resolve().parent
    opts = config.execution
    env = {**os.environ, **opts.env}
    try:
        command = engine_command(opts, cwd)
        probe = subprocess.run(
            [*command, "--help"],
            cwd=cwd,
            env=env,
            check=False,
            timeout=60,
            capture_output=True,
        )
        if probe.returncode or b"--config_file" not in probe.stdout + probe.stderr:
            return _fail("inference-perf", "expected --config_file in engine help")
        if Path(command[0]).stem != "inference-perf":
            return _pass(
                "inference-perf",
                "custom command supports --config_file; version unavailable",
            )
        executable = Path(command[0])
        python = executable.with_name("python.exe" if os.name == "nt" else "python")
        if os.name != "nt":
            with executable.open("rb") as stream:
                first = stream.readline(512)
            if first.startswith(b"#!/") and b"python" in first:
                python = Path(os.fsdecode(first[2:].strip()))
        if not python.is_file():
            return _warning(
                "engine-version",
                "engine runs; Python interpreter unavailable for schema check",
            )
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            files = []
            for name in names:
                for _, plan in plans(config, name, cwd, folder):
                    files.append(build_config(config, name, folder, plan))
            probe = subprocess.run(
                [str(python), "-I", "-c", _SCHEMA_CHECK],
                cwd=cwd,
                env=env,
                check=False,
                input=yaml.safe_dump(files).encode(),
                timeout=120,
                capture_output=True,
            )
            if probe.returncode or not probe.stdout.strip():
                return _fail(
                    "engine-config",
                    "inference-perf rejected the configuration or local tokenizer; check generated settings",
                )
            return _pass(
                "inference-perf",
                probe.stdout.decode(errors="replace").strip().splitlines()[-1],
            )
    except ConfigError as exc:
        return _fail("engine-config", str(exc))
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError) as exc:
        return _fail(
            "inference-perf",
            type(exc).__name__ + ": engine unavailable or invalid configuration",
        )


# Run with the engine interpreter, which can have different dependencies from this CLI.
_SCHEMA_CHECK = """
import sys, yaml, platform
from importlib.metadata import version
from inference_perf.config import read_config
from pathlib import Path
seen=set()
for settings in yaml.safe_load(sys.stdin.buffer.read()):
    cfg=read_config(cli_overrides=settings)
    if cfg.tokenizer:
        name=cfg.tokenizer.pretrained_model_name_or_path
        if name and Path(name).exists() and name not in seen:
            from transformers import AutoTokenizer
            AutoTokenizer.from_pretrained(name,local_files_only=True,trust_remote_code=False)
            seen.add(name)
print('inference-perf',version('inference-perf'),'Python',platform.python_version())
"""


def preflight(config, path, names, *, probe_target=True, timeout=5):
    checks = [
        _check_python(),
        _pass("config-file", str(path)),
        *_resources(config),
        _check_output(config, path),
    ]
    perf = [n for n in names if n != "accept"]
    if perf:
        checks.append(_engine(config, path, perf))
        tokenizer = config.target.tokenizer
        if tokenizer:
            token_path = path.resolve().parent / tokenizer
            if token_path.exists():
                checks.append(_pass("tokenizer", "local tokenizer found"))
            elif Path(tokenizer).is_absolute() or tokenizer.startswith("."):
                checks.append(_fail("tokenizer", "local tokenizer missing"))
            else:
                checks.append(
                    _warning("tokenizer", "remote tokenizer resolved during execution")
                )
    if probe_target and config.target.server_type != "mock":
        try:
            checks.append(
                _pass("target-service", Client(config.target, timeout).models())
            )
        except (OSError, HTTPException, ValueError, TypeError) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            checks.append(_fail("target-service", str(exc)))
    return EnvironmentReport(tuple(checks))


def _check_output(config: MoziaConfig, config_path: Path) -> EnvironmentCheck:
    output = result_directory(config_path, config.output.directory, "environment-check")
    parent = output
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        return _fail("output-directory", f"{parent} is not writable")
    try:
        free = shutil.disk_usage(parent).free
        with tempfile.TemporaryFile(dir=parent) as probe:
            probe.write(b"mozia-infer")
    except OSError:
        return _fail("output-directory", f"cannot write to {parent}")
    return _pass("output-directory", f"{output} writable, free {free // 2**20} MiB")


def run_environment_check(
    config_path: str | Path, *, probe_target: bool = True, timeout: float = 3.0
) -> EnvironmentReport:
    path = Path(config_path)
    checks: list[EnvironmentCheck] = [_check_python()]
    if not path.is_file():
        checks.append(
            _fail("config-file", f"configuration file does not exist: {path}")
        )
        return EnvironmentReport(tuple(checks))
    checks.append(_pass("config-file", f"configuration file found at {path}"))
    try:
        config = load_config(path)
    except (ConfigError, OSError) as exc:
        checks.append(_fail("config", str(exc)))
        return EnvironmentReport(tuple(checks))
    names = [name for name, test in config.tests.items() if test.enabled]
    return preflight(
        config,
        path,
        names,
        probe_target=probe_target and config.execution.probe_target,
        timeout=timeout,
    )
