"""Select tests once, dispatch them and record their results."""

import zipfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

from . import acceptance
from .artifacts import archive_results, result_directory, write_json, write_report
from .config import ConfigError, MoziaConfig, load_config, redact
from .environment import preflight
from .performance import engine as performance
from .registry import PERFORMANCE_TESTS
from .results import AcceptanceReport, ErrorType, Status, TestRunResult, failure
from .validation import report_issues, verify_archive


def _accept(
    config: MoziaConfig,
    directory: Path,
    cwd: Path,
    timeout: float | None = None,
    *,
    hardware=None,
    report_info=None,
) -> AcceptanceReport:
    timeout = timeout or min(config.execution.timeout_seconds, 30)
    from .reports.collect import begin, export

    capture = begin(config, cwd, hardware, report_info)
    report = acceptance.execute(
        config.target, timeout, config.tests["accept"].options, cwd, capture=capture
    )
    write_report(directory, "acceptance-report", report.to_dict(), config.output.format)
    export(directory, capture, report, config.target.api_key)
    return replace(report, html_path=str(directory / "acceptance.html"))


def run_acceptance(
    config_path: str | Path, *, timeout: float | None = None, report_info=None
) -> AcceptanceReport:
    path = Path(config_path)
    config = load_config(path)
    stamp = _timestamp()
    directory = result_directory(path, config.output.directory, stamp)
    if "{timestamp}" not in config.output.directory:
        directory = directory / stamp
    directory.mkdir(parents=True, exist_ok=False)
    return _accept(
        config, directory, path.resolve().parent, timeout, report_info=report_info
    )


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _run_one(
    config: MoziaConfig,
    name: str,
    directory: Path,
    cwd: Path,
    *,
    hardware=None,
    report_info=None,
) -> TestRunResult:
    directory.mkdir(parents=True, exist_ok=False)
    started = monotonic()
    try:
        if name == "accept":
            report = _accept(
                config, directory, cwd, hardware=hardware, report_info=report_info
            )
            details = (
                {"status": Status.PASSED.value}
                if report.passed
                else failure(
                    ErrorType.ACCEPTANCE,
                    "deployment checks failed (see acceptance-report)",
                )
            )
        else:
            details = performance.execute(config, name, directory, cwd)
    except ConfigError as exc:
        details = failure(ErrorType.CONFIG, str(exc))
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        details = failure(ErrorType.EXECUTION, str(exc))
    result = TestRunResult(
        name,
        output_directory=str(directory),
        duration_seconds=monotonic() - started,
        **details,
    )
    write_report(directory, "run-summary", result.to_dict(), config.output.format)
    return result


def run_tests(
    config_path: str | Path,
    selected: list[str] | None = None,
    *,
    timestamp: str | None = None,
    report_info=None,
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
            blocked = ErrorType.PREFLIGHT.value
            reason = ", ".join(c.name for c in env.checks if c.status == "fail")
            results.append(
                TestRunResult(
                    "environment",
                    Status.FAILED.value,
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
                        Status.SKIPPED.value,
                        str(root),
                        0,
                        error=f"blocked by {blocked}",
                        category=blocked,
                    )
                )
                continue
            result = _run_one(
                config,
                name,
                root / name,
                path.parent,
                hardware=env.hardware,
                report_info=report_info,
            )
            results.append(result)
            if result.status != Status.PASSED:
                if name == "accept":
                    blocked = ErrorType.ACCEPTANCE.value
                elif PERFORMANCE_TESTS[name].block_on_failure:
                    blocked = name
    except KeyboardInterrupt:
        results.append(
            TestRunResult(
                "run",
                Status.CANCELLED.value,
                str(root),
                0,
                error="interrupted",
                category=ErrorType.CANCELLED.value,
            )
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        results.append(
            TestRunResult(
                "run",
                Status.FAILED.value,
                str(root),
                0,
                error=str(exc),
                category=ErrorType.EXECUTION.value,
            )
        )
    issues = report_issues(results, fmt)
    if issues and all(r.status == Status.PASSED.value for r in results):
        results.append(
            TestRunResult(
                "validation",
                Status.FAILED.value,
                str(root),
                0,
                error=str(issues),
                category=ErrorType.VALIDATION.value,
            )
        )
    write_report(
        root, "validation-report", {"valid": not issues, "issues": issues}, fmt
    )
    batch = {
        "run_id": run_id,
        "started_at": started,
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "status": next(
            (r.status for r in results if r.status != Status.PASSED.value),
            Status.PASSED.value,
        ),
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
                    Status.FAILED.value,
                    str(root),
                    0,
                    error=str(exc),
                    category=ErrorType.ARCHIVE.value,
                )
            )
            write_report(
                root,
                "run",
                batch
                | {
                    "status": Status.FAILED.value,
                    "results": [r.to_dict() for r in results],
                },
                fmt,
            )
    return results


def run_test(
    config_path: str | Path, test_type: str, *, timestamp: str | None = None
) -> TestRunResult:
    results = run_tests(config_path, [test_type], timestamp=timestamp)
    return next((r for r in results if r.status != Status.PASSED.value), results[-1])
