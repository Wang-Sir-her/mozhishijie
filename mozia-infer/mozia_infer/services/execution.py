from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any, Mapping

from ..adapters.process import CommandRunner
from ..config import ConfigError, MoziaConfig


class TestExecutionService:
    """Application service for test execution. Process details stay in CommandRunner."""

    def __init__(self, config: MoziaConfig, runner: CommandRunner | None = None) -> None:
        self.config = config
        self.runner = runner or CommandRunner()

    @staticmethod
    def merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(base)
        for key, value in override.items():
            result[key] = TestExecutionService.merge(result[key], value) if isinstance(value, Mapping) and isinstance(result.get(key), dict) else value
        return result

    def command(self, generated_config: Path) -> tuple[str, ...]:
        parts = tuple(part.strip("'\"") for part in shlex.split(self.config.execution.inference_perf_command, posix=False))
        if not parts:
            raise ConfigError("execution.inference_perf_command is empty")
        extras = tuple(self.config.execution.extra_args)
        if Path(parts[0]).name.lower() in {"python", "python.exe", "python3", "python3.exe"}:
            return parts + extras
        return parts + ("--config_file", str(generated_config), *extras)
