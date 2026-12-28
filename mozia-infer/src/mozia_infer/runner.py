"""Select tests once, dispatch them and record their results."""

import zipfile
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, time
from uuid import uuid4

from .analysis.runtime import capture, analyze
from .collectors import prometheus as monitoring
from .config import ConfigError, MoziaConfig, load_config, redact
from .core.contracts import Context
from .core.results import AcceptanceReport, ErrorType, Status, TestRunResult, failure
from .environment import preflight
from .executors import acceptance
from .workflows import performance
from .infrastructure.archive import archive_results, verify_archive
from .infrastructure.artifacts import result_directory, write_json, write_report, remove_details
from .infrastructure.process import Terminated
from .registry import select, task_for
from .validation import report_issues


def _publish(directory, keep_raw):
    from .reports.renderer import write_html

    source = directory / 'report.json'
    raw = directory / 'raw'
    write_json(source, analyze(raw))
    write_html(source, directory / 'report.html')
    if not keep_raw:
        for folder in raw.iterdir():
            if folder.is_dir():
                remove_details(folder)


def run_acceptance(
    config_path: str | Path, *, timeout: float | None = None
) -> AcceptanceReport:
    path = Path(config_path)
    config = load_config(path)
    stamp = _timestamp()
    directory = result_directory(path, config.output.directory, stamp)
    if "{timestamp}" not in config.output.directory:
        directory = directory / stamp
    directory.mkdir(parents=True, exist_ok=False)

    started = time()
    report = acceptance.capture(config, directory, path.resolve().parent, timeout)
    finished = time()
    resources = monitoring.collect(config.monitoring, directory, started, finished)
    incomplete = config.monitoring.get('required') and any(not row['complete'] for row in resources.values())
    details = {'status': 'passed' if report.passed and not incomplete else 'failed'}
    capture(Context(config, 'accept', directory, path.resolve().parent), details, started, finished, resources)
    _publish(directory, True)
    if incomplete:
        raise ValueError('incomplete Prometheus samples')
    return report


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _run_one(
    config: MoziaConfig, name: str, directory: Path, cwd: Path
) -> TestRunResult:
    directory.mkdir(parents=True, exist_ok=False)
    started = monotonic()
    start_time = time()
    context = Context(config, name, directory, cwd)
    try:
        details = task_for(config, name).execute(context)
    except ConfigError as exc:
        details = failure(ErrorType.CONFIG, str(exc))
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        details = failure(ErrorType.EXECUTION, str(exc))

    try:
        end_time = time()
        resources = monitoring.collect(config.monitoring, directory, start_time, end_time)
        if config.monitoring.get('required') and any(not row['complete'] for row in resources.values()):
            if details['status'] == Status.PASSED:
                details.update(failure(ErrorType.VALIDATION, 'incomplete Prometheus samples'))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        resources = {}
        if config.monitoring.get('required') and details['status'] == Status.PASSED:
            details.update(failure(ErrorType.VALIDATION, f'monitoring failed: {exc}'))
    try:
        capture(context, details, start_time, end_time, resources)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        details.update(failure(ErrorType.VALIDATION, f'raw evidence failed: {exc}'))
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
    render: bool = True,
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
    names = select(config, names)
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
    terminated = False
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
            result = _run_one(config, name, root / name, path.parent)
            results.append(result)
            if result.status != Status.PASSED and task_for(config, name).blocking:
                blocked = result.category if task_for(config, name).prerequisite else name
    except KeyboardInterrupt as exc:
        terminated = isinstance(exc, Terminated)
        results.append(
            TestRunResult(
                "run",
                Status.CANCELLED.value,
                str(root),
                0,
                error="terminated" if terminated else "interrupted",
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
    if render and not any(item.status == Status.CANCELLED for item in results):
        for item in tuple(results):
            directory = Path(item.output_directory)
            if directory == root or not (directory / 'raw' / 'run.json').is_file():
                continue
            try:
                _publish(directory, config.output.keep_raw or item.status != Status.PASSED)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                results.append(TestRunResult('report', Status.FAILED.value, str(directory), 0,
                                             error=str(exc), category=ErrorType.REPORT.value))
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
