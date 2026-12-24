import time
from http.client import HTTPException

from ..infrastructure.http import Client
from ..core.models import ConfigError
from ..core.checks import positive
from ..core.results import ErrorType, failure
from .common import Strategy, check_rates, constant


def _recover(config, seconds):
    deadline = time.monotonic() + seconds
    while True:
        try:
            client = Client(
                config.target, min(5, max(0.01, deadline - time.monotonic()))
            )
            if not client.model:
                client.models()
            client.chat()
            return True
        except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError):
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(1, max(0, deadline - time.monotonic())))


class Stress(Strategy):
    options = frozenset({"rates", "seconds", "max_rate", "recovery_seconds"})
    block_on_failure = True

    def validate(self, options, perf, target, enabled):
        load = perf.get("load", {})
        if "stages" in load:
            if len(load["stages"]) > 1:
                raise ConfigError(
                    "use stress.options.rates for multiple levels so thresholds can stop escalation"
                )
            if (
                load.get("type", "constant") != "constant"
                or positive(load["stages"][0].get("rate"), "stress.rate") > 4
            ):
                raise ConfigError(
                    "use stress.options for rates over 4 or custom limits"
                )
            return
        check_rates(options)
        positive(options.get("recovery_seconds", 10), "recovery_seconds")
        max_rate = positive(options.get("max_rate", 4), "max_rate")
        if max(options.get("rates", [1, 2, 4])) > max_rate:
            raise ConfigError("stress exceeds max_rate")

    def build_plans(self, config, options, cwd, root):
        for rate in options.get("rates", [1, 2, 4]):
            yield {"rate": rate}, {"load": constant(rate, options.get("seconds", 10))}

    def evaluate(self, config, options, summary, failed):
        if config.execution.probe_target and config.target.server_type != "mock":
            summary["recovered"] = _recover(config, options.get("recovery_seconds", 10))
            if not summary["recovered"]:
                return failed or failure(
                    ErrorType.THRESHOLD, "service did not recover after stress"
                )
        return failed
