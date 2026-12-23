from __future__ import annotations

import importlib.util
import os
import platform
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .artifacts import result_directory
from .config import ConfigError, MoziaConfig, load_config
from .executors.performance import engine_command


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


def _check_inference_perf(config: MoziaConfig, config_path: Path) -> EnvironmentCheck:
    if not any(test.enabled for name, test in config.tests.items() if name != "accept"):
        return _pass(
            "inference-perf", "not required for deployment acceptance", required=False
        )
    try:
        command = engine_command(config.execution, config_path.resolve().parent)
    except (ConfigError, FileNotFoundError) as exc:
        return _fail("inference-perf", str(exc))
    return _pass("inference-perf", f"command available at {command[0]}")


def _check_dependency() -> EnvironmentCheck:
    if importlib.util.find_spec("yaml") is None:
        return _fail("python-dependency", "PyYAML is not installed")
    return _pass("python-dependency", "PyYAML is available")


def _check_output(config: MoziaConfig, config_path: Path) -> EnvironmentCheck:
    output = result_directory(config_path, config.output.directory, "environment-check")
    parent = output
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        return _fail("output-directory", f"{parent} is not writable")
    return _pass("output-directory", f"{output} can be written")


def _check_target(config: MoziaConfig, timeout: float) -> EnvironmentCheck:
    request = urllib.request.Request(config.target.base_url, method="HEAD")
    try:
        context = None if config.target.verify_tls else ssl._create_unverified_context()
        with urllib.request.urlopen(
            request, timeout=timeout, context=context
        ) as response:
            return _pass(
                "target-service",
                f"{config.target.base_url} responded with HTTP {response.status}",
                required=False,
            )
    except urllib.error.HTTPError as exc:
        exc.close()
        return _pass(
            "target-service",
            f"{config.target.base_url} responded with HTTP {exc.code}",
            required=False,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return _warning(
            "target-service",
            f"{config.target.base_url} is not reachable: {reason}",
            required=False,
        )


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
    checks.extend(
        (
            _check_dependency(),
            _check_inference_perf(config, path),
            _check_output(config, path),
        )
    )
    if probe_target:
        checks.append(_check_target(config, timeout))
    return EnvironmentReport(tuple(checks))
