import shutil
import time
from pathlib import Path

from ..analysis.metrics import validate_reports
from ..analysis.soak import split_windows
from ..core.models import ConfigError, MoziaConfig
from ..core.results import ErrorType, Status, failure
from ..executors.inference_perf import engine_command, invoke, build_config as engine_settings
from ..infrastructure.artifacts import write_json
from ..workloads.catalog import PERFORMANCE_TESTS
from ..workloads.sweep import execute_sweep


def plans(config, name, cwd, root):
    test = config.tests[name]
    options = test.options
    native = test.inference_perf
    if {'stages','sweep'}.intersection(native.get('load', {})):
        yield {"native": True}, {}
        return
    yield from PERFORMANCE_TESTS[name].build_plans(config, options, cwd, root)


def build_config(config, name, directory, plan=None):
    options = PERFORMANCE_TESTS[name].report_options(config.tests[name].options)
    return engine_settings(config, name, directory, plan, report_options=options)


def _case(config, name, folder, cwd, plan, timeout, storage=None):
    storage = storage or folder
    settings = build_config(config, name, storage, plan)
    result = invoke(config, folder, cwd, settings, timeout, storage)
    if 'status' in result:
        return result
    strategy = PERFORMANCE_TESTS[name]
    try:
        metrics = validate_reports(storage, settings, strategy.require_goodput)
        if name == 'soak' and config.tests[name].options.get('continuous'):
            prefix = settings['storage']['local_storage'].get('report_file_prefix') or ''
            metrics['windows'] = split_windows(storage / f'{prefix}per_request_lifecycle_metrics.json',
                                               config.tests[name].options, metrics)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
    ) as exc:
        return result | failure(
            ErrorType.VALIDATION, f"invalid performance report: {exc}"
        )
    passed = strategy.meets_threshold(metrics, config.tests[name].options)
    result.update(metrics=metrics, meets_threshold=passed, status=Status.PASSED.value)
    if not passed:
        result.update(failure(ErrorType.THRESHOLD, "performance threshold not met"))
    return result


def execute(config: MoziaConfig, name: str, directory: Path, cwd: Path) -> dict:
    if name == 'capacity' and 'sweep' in config.tests[name].inference_perf.get('load', {}):
        return execute_sweep(config, directory, cwd, _case)
    options = config.tests[name].options
    cases = list(plans(config, name, cwd, directory))
    strategy = PERFORMANCE_TESTS[name]
    if not cases:
        raise ConfigError(f"{name} produced no workload cases")
    records = []
    deadline = time.monotonic() + config.execution.timeout_seconds
    summary = {"cases": records, "planned": len(cases)}
    summary['parameters'] = [params for params, plan in cases]

    for index, (params, plan) in enumerate(cases, 1):
        folder = directory if len(cases) == 1 else directory / f"case-{index:04d}"
        folder.mkdir(exist_ok=True)
        storage = directory / 'raw' / f'case-{index:04d}'
        storage.mkdir(mode=0o700, parents=True, exist_ok=True)
        if name == 'replay' and (directory / 'trace.csv').exists():
            shutil.copyfile(directory / 'trace.csv', storage / 'trace.csv')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            details = failure(ErrorType.TIMEOUT, "test deadline exceeded")
        else:
            details = _case(config, name, folder, cwd, plan, remaining, storage)
        record = {"parameters": params, "folder": folder.name, **details}
        records.append(record)
        write_json(folder / "case-result.json", record)
        write_json(directory / "performance-summary.json", summary)
        if details["status"] == Status.PASSED:
            continue
        if details["status"] == Status.TIMEOUT or not strategy.continue_after_failure(
            record
        ):
            break
    failed = next((r for r in records if r["status"] != Status.PASSED), None)
    if records[-1]["status"] == Status.TIMEOUT:
        failed = records[-1]
    failed = strategy.evaluate(config, options, summary, failed)
    summary["status"] = failed["status"] if failed else Status.PASSED.value
    if failed:
        summary["error"] = failed["error"]
        summary["category"] = failed["category"]
    write_json(directory / "performance-summary.json", summary)
    focus = (
        (records[-1] | failed)
        if failed
        else next(r for r in reversed(records) if r["status"] == Status.PASSED)
    )
    details = {
        key: focus[key]
        for key in (
            "command",
            "stdout_file",
            "stderr_file",
            "return_code",
            "error",
            "category",
        )
        if key in focus
    }
    return {"status": summary["status"], **details}
