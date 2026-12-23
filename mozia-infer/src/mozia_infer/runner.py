"""Select tests once, dispatch them and record their results."""

import json
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

import yaml

from .artifacts import archive_results, result_directory, write_json, write_report
from .config import ConfigError, MoziaConfig, load_config, redact
from .environment import preflight
from .executors import acceptance, performance
from .validation import verify_archive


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


def _accept(
    config: MoziaConfig, directory: Path, cwd: Path, timeout: float | None = None
) -> acceptance.AcceptanceReport:
    timeout = timeout or min(config.execution.timeout_seconds, 30)
    report = acceptance.execute(
        config.target, timeout, config.tests["accept"].options, cwd
    )
    write_report(directory, "acceptance-report", report.to_dict(), config.output.format)
    return report


def run_acceptance(
    config_path: str | Path, *, timeout: float | None = None
) -> acceptance.AcceptanceReport:
    path = Path(config_path)
    config = load_config(path)
    stamp = _timestamp()
    directory = result_directory(path, config.output.directory, stamp)
    if "{timestamp}" not in config.output.directory:
        directory = directory / stamp
    directory.mkdir(parents=True, exist_ok=False)
    return _accept(config, directory, path.resolve().parent, timeout)


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _run_one(
    config: MoziaConfig, name: str, directory: Path, cwd: Path
) -> TestRunResult:
    directory.mkdir(parents=True, exist_ok=False)
    started = monotonic()
    try:
        if name == "accept":
            report = _accept(config, directory, cwd)
            details = {"status": "passed" if report.passed else "failed"}
            if not report.passed:
                details["error"] = "deployment checks failed (see acceptance-report)"
        else:
            details = performance.execute(config, name, directory, cwd)
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        details = {"status": "failed", "error": str(exc)}
    if details.get("error"):
        if details["status"] == "timeout":
            details["category"] = "timeout"
        elif name == "accept":
            details["category"] = "acceptance"
        elif details.get("return_code") == 0:
            details["category"] = (
                "validation"
                if "invalid performance" in details["error"]
                else "threshold"
            )
        else:
            details["category"] = "execution"
    result = TestRunResult(
        name,
        output_directory=str(directory),
        duration_seconds=monotonic() - started,
        **details,
    )
    write_report(directory, "run-summary", result.to_dict(), config.output.format)
    return result


def _report_issues(results, fmt):
    issues = []
    for item in results:
        if item.status != "passed":
            issues.append(f"{item.test_type}: {item.error}")
            continue
        folder = Path(item.output_directory)
        try:
            parse = yaml.safe_load if fmt == "yaml" else json.loads
            saved = parse((folder / f"run-summary.{fmt}").read_text(encoding="utf-8"))
            if saved != item.to_dict():
                issues.append(f"{item.test_type}: inconsistent run summary")
            if item.test_type == "accept":
                report = parse(
                    (folder / f"acceptance-report.{fmt}").read_text(encoding="utf-8")
                )
                checks = report["checks"]
                if (
                    not report["passed"]
                    or not checks
                    or not all(c["status"] == "pass" for c in checks)
                ):
                    issues.append("inconsistent acceptance report")
            else:
                summary = json.loads(
                    (folder / "performance-summary.json").read_text(encoding="utf-8")
                )
                if (
                    item.return_code != 0
                    or summary["status"] != "passed"
                    or not summary["cases"]
                    or len(summary["cases"]) != summary["planned"]
                ):
                    issues.append(f"{item.test_type}: inconsistent performance result")
        except (OSError, KeyError, ValueError, TypeError, yaml.YAMLError) as exc:
            issues.append(f"{item.test_type}: invalid result ({type(exc).__name__})")
    return issues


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
    if "accept" in names or (
        config.tests["accept"].enabled and config.target.server_type != "mock"
    ):
        names = ["accept", *[n for n in names if n != "accept"]]
    stamp = timestamp or _timestamp()
    root = result_directory(path, config.output.directory, stamp)
    run_id = f"{stamp}-{uuid4().hex[:8]}"
    if "{timestamp}" not in config.output.directory:
        root = root / run_id
    try:
        root.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        root = root.parent / run_id
        root.mkdir(exist_ok=False)
    fmt = config.output.format
    started = datetime.now(timezone.utc).isoformat()
    snapshot = redact(config.to_dict())
    snapshot["selected"] = names
    write_report(root, "config", snapshot, fmt)
    results = []
    blocked = None
    try:
        env = preflight(config, path, names, probe_target=config.execution.probe_target)
        write_report(root, "environment", env.to_dict(), fmt)
        if env.failed:
            blocked = "preflight"
            reason = ", ".join(c.name for c in env.checks if c.status == "fail")
            results.append(
                TestRunResult(
                    "environment",
                    "failed",
                    str(root),
                    0,
                    error=reason,
                    category=blocked,
                )
            )
        for name in names:
            if blocked:
                results.append(
                    TestRunResult(
                        name,
                        "skipped",
                        str(root),
                        0,
                        error=f"blocked by {blocked}",
                        category=blocked,
                    )
                )
                continue
            result = _run_one(config, name, root / name, path.parent)
            results.append(result)
            if result.status != "passed" and name in {"accept", "stress"}:
                blocked = "acceptance" if name == "accept" else "stress"
    except KeyboardInterrupt:
        results.append(
            TestRunResult(
                "run",
                "cancelled",
                str(root),
                0,
                error="interrupted",
                category="cancelled",
            )
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        results.append(
            TestRunResult(
                "run", "failed", str(root), 0, error=str(exc), category="execution"
            )
        )
    issues = _report_issues(results, fmt)
    if issues and all(r.status == "passed" for r in results):
        results.append(
            TestRunResult(
                "validation",
                "failed",
                str(root),
                0,
                error=str(issues),
                category="validation",
            )
        )
    write_report(
        root, "validation-report", {"valid": not issues, "issues": issues}, fmt
    )
    batch = {
        "run_id": run_id,
        "started_at": started,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "status": next((r.status for r in results if r.status != "passed"), "passed"),
        "results": [r.to_dict() for r in results],
    }
    write_report(root, "run", batch, fmt)
    if config.output.archive:
        try:
            destination = archive_results(root)
            valid, errors = verify_archive(destination)
            if not valid:
                raise ValueError(str(errors))
            write_json(
                root.parent / (root.name + ".verification.json"),
                {"run_id": run_id, "archive": destination.name, "verified": True},
            )
        except (
            OSError,
            ValueError,
            RuntimeError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
        ) as exc:
            results.append(
                TestRunResult(
                    "archive",
                    "failed",
                    str(root),
                    0,
                    error=str(exc),
                    category="archive",
                )
            )
            write_report(
                root,
                "run",
                batch | {"status": "failed", "results": [r.to_dict() for r in results]},
                fmt,
            )
    return results


def run_test(
    config_path: str | Path, test_type: str, *, timestamp: str | None = None
) -> TestRunResult:
    results = run_tests(config_path, [test_type], timestamp=timestamp)
    return next((r for r in results if r.status != "passed"), results[-1])
