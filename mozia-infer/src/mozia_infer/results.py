"""Stable wire values for CLI output, saved reports and batch decisions."""

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class Status(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class ErrorType(str, Enum):
    CONFIG = "config"
    PREFLIGHT = "preflight"
    EXECUTION = "execution"
    ACCEPTANCE = "acceptance"
    TIMEOUT = "timeout"
    VALIDATION = "validation"
    THRESHOLD = "threshold"
    ARCHIVE = "archive"
    CANCELLED = "cancelled"


def failure(category: ErrorType, message: str) -> dict[str, str]:
    status = Status.TIMEOUT if category == ErrorType.TIMEOUT else Status.FAILED
    return {"status": status.value, "category": category.value, "error": message}


@dataclass(frozen=True)
class TestRunResult:
    test_type: str
    status: str
    output_directory: str
    duration_seconds: float
    command: tuple[str, ...] = ()
    return_code: int | None = None
    stdout_file: str | None = None
    stderr_file: str | None = None
    error: str | None = None
    category: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"command": list(self.command)}


@dataclass(frozen=True)
class AcceptanceCheck:
    name: str
    status: str
    message: str
    latency_ms: float | None = None
    thinking_parameter: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if self.thinking_parameter is None:
            result.pop("thinking_parameter")
        return result


@dataclass(frozen=True)
class AcceptanceReport:
    checks: tuple[AcceptanceCheck, ...]
    model: str
    base_url: str
    html_path: str | None = None

    @property
    def passed(self) -> bool:
        return all(check.status == "pass" for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "model": self.model,
            "base_url": self.base_url,
            "checks": [check.to_dict() for check in self.checks],
        }
