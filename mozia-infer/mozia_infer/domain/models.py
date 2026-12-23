from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class RunStatus(str, Enum):
    CREATED = "created"
    ENVIRONMENT_CHECKING = "environment_checking"
    ACCEPTANCE_RUNNING = "acceptance_running"
    TEST_RUNNING = "test_running"
    RESULT_VALIDATING = "result_validating"
    ARCHIVING = "archiving"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class RunContext:
    run_id: str
    config_path: Path
    result_directory: Path
    started_at: datetime
    metadata: dict[str, Any]

    @classmethod
    def create(cls, config_path: str | Path, result_directory: str | Path, run_id: str) -> "RunContext":
        return cls(run_id, Path(config_path), Path(result_directory), datetime.now(timezone.utc), {})
