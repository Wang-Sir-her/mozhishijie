"""Execute registered deployment checks against one shared client."""

import time
import urllib.error
from http.client import HTTPException
from pathlib import Path

from ...infrastructure.http import Client
from ...core.models import TargetConfig
from ...core.results import AcceptanceCheck, AcceptanceReport
from ...core.results import ErrorType, failure
from ...infrastructure.artifacts import write_json, write_report


def capture(config, directory, cwd, timeout=None):
    report = execute(config.target, timeout or min(config.execution.timeout_seconds, 30),
                     config.tests['accept'].options, cwd)
    raw = directory / 'raw'
    raw.mkdir(mode=0o700, exist_ok=True)
    write_json(raw / 'checks.json', report.to_dict())
    write_report(directory, 'acceptance-report', report.to_dict(), config.output.format)
    return report


def run(context):
    report = capture(context.config, context.directory, context.cwd)
    if not report.passed:
        return failure(ErrorType.ACCEPTANCE, 'deployment checks failed (see acceptance-report)')
    return {'status': 'passed'}


def execute(
    target: TargetConfig, timeout: float, options=None, cwd=Path(".")
) -> AcceptanceReport:
    from .checks import BASIC_CHECKS, OPTIONAL_CHECKS

    client = Client(target, timeout)
    options = options or {}
    cases = {
        **BASIC_CHECKS,
        **{key: OPTIONAL_CHECKS[key].run for key in options.get("checks", [])},
    }
    checks = []
    for name, case in cases.items():
        start = time.monotonic()
        try:
            details = case(client, options, cwd) or {}
            status = "pass"
        except (
            OSError,
            HTTPException,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            status = "fail"
            details = {"message": str(exc) or type(exc).__name__}
        checks.append(
            AcceptanceCheck(
                name=name,
                status=status,
                latency_ms=(time.monotonic() - start) * 1000,
                **({"message": "ok"} | details),
            )
        )
    return AcceptanceReport(tuple(checks), client.model, target.base_url)
