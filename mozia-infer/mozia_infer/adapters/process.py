from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class CommandResult:
    return_code: int | None
    status: str
    error: str | None


class CommandRunner:
    """Process adapter. It owns subprocess details, timeout handling and log files."""

    def run(self, command: Sequence[str], *, cwd: Path | None, env: dict[str, str], timeout: int, stdout_path: Path, stderr_path: Path) -> CommandResult:
        try:
            with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open("w", encoding="utf-8") as stderr:
                process = subprocess.run(command, cwd=cwd, env={**os.environ, **env}, stdout=stdout, stderr=stderr, timeout=timeout, check=False)
            return CommandResult(process.returncode, "passed" if process.returncode == 0 else "failed", None)
        except FileNotFoundError as exc:
            return CommandResult(None, "failed", str(exc))
        except subprocess.TimeoutExpired:
            return CommandResult(None, "timeout", f"test exceeded timeout of {timeout} seconds")
