"""Execute registered deployment checks against one shared client."""

import time
import urllib.error
from http.client import HTTPException
from pathlib import Path

from ..client import Client
from ..config import TargetConfig
from ..results import AcceptanceCheck, AcceptanceReport


def execute(
    target: TargetConfig, timeout: float, options=None, cwd=Path(".")
) -> AcceptanceReport:
    from ..registry import BASIC_CHECKS, OPTIONAL_CHECKS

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
