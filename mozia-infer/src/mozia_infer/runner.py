"""Select tests once, dispatch them and record their results."""

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any

from .artifacts import result_directory, write_json
from .config import ConfigError, MoziaConfig, load_config
from .executors import acceptance, performance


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"command": list(self.command)}


def _accept(
    config: MoziaConfig, directory: Path, timeout: float | None = None
) -> acceptance.AcceptanceReport:
    timeout = timeout or min(config.execution.timeout_seconds, 30)
    report = acceptance.execute(config.target, timeout)
    write_json(directory / "acceptance-report.json", report.to_dict())
    return report


def run_acceptance(
    config_path: str | Path, *, timeout: float | None = None
) -> acceptance.AcceptanceReport:
    path = Path(config_path)
    config = load_config(path)
    directory = result_directory(path, config.output.directory, _timestamp())
    directory.mkdir(parents=True, exist_ok=True)
    return _accept(config, directory, timeout)


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _run_one(
    config: MoziaConfig, name: str, directory: Path, cwd: Path
) -> TestRunResult:
    directory.mkdir(parents=True, exist_ok=False)
    started = monotonic()
    try:
        if name == "accept":
            report = _accept(config, directory)
            details = {"status": "passed" if report.passed else "failed"}
            if not report.passed:
                details["error"] = (
                    "deployment checks failed (see acceptance-report.json)"
                )
        else:
            details = performance.execute(config, name, directory, cwd)
    except (OSError, ValueError) as exc:
        details = {"status": "failed", "error": str(exc)}
    result = TestRunResult(
        name,
        output_directory=str(directory),
        duration_seconds=monotonic() - started,
        **details,
    )
    write_json(directory / "run-summary.json", result.to_dict())
    return result


def run_tests(
    config_path: str | Path,
    selected: list[str] | None = None,
    *,
    timestamp: str | None = None,
) -> list[TestRunResult]:
    path = Path(config_path).resolve()
    config = load_config(path)
    names = selected or [name for name, test in config.tests.items() if test.enabled]
    if not names or len(set(names)) != len(names):
        raise ConfigError("select at least one enabled test and specify each type once")
    for name in names:
        if name not in config.tests:
            raise ConfigError(f"unknown test type {name!r}")
        if not config.tests[name].enabled:
            raise ConfigError(f"test type {name!r} is disabled")
    root = result_directory(path, config.output.directory, timestamp or _timestamp())
    if any((root / name).exists() for name in names):
        root = root / _timestamp()
    return [_run_one(config, name, root / name, path.parent) for name in names]


def run_test(
    config_path: str | Path, test_type: str, *, timestamp: str | None = None
) -> TestRunResult:
    return run_tests(config_path, [test_type], timestamp=timestamp)[0]
