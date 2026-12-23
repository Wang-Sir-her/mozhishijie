import math

from ..config import ConfigError
from ..config.validate import fraction, positive
from ..results import ErrorType, failure
from .common import Strategy, constant


class Soak(Strategy):
    options = frozenset({"rate", "seconds", "window_seconds", "max_drift"})

    def validate(self, options, perf, target, enabled):
        window = positive(options.get("window_seconds", 30), "window_seconds", True)
        seconds = positive(options.get("seconds", 60), "seconds", True)
        rate = positive(options.get("rate", 1), "rate")
        fraction(options.get("max_drift", 1), "max_drift")
        if rate * (seconds % window or window) < 1:
            raise ConfigError("final soak window schedules zero requests")
        if math.ceil(seconds / window) > 10000:
            raise ConfigError("too many soak windows")

    def build_plans(self, config, options, cwd, root):
        remaining = options.get("seconds", 60)
        while remaining:
            seconds = min(remaining, options.get("window_seconds", 30))
            yield (
                {"seconds": seconds, "rate": options.get("rate", 1)},
                {"load": constant(options.get("rate", 1), seconds)},
            )
            remaining -= seconds

    def evaluate(self, config, options, summary, failed):
        if failed:
            return failed
        records = summary["cases"]
        drift = {}
        for key in ("requests_per_sec", "latency", "ttft", "tpot"):
            baseline = records[0]["metrics"].get(key)
            if baseline:
                drift[key] = max(abs(r["metrics"][key] / baseline - 1) for r in records)
        summary["max_relative_drift"] = drift
        if any(change > options.get("max_drift", 1) for change in drift.values()):
            return failure(ErrorType.THRESHOLD, "soak drift exceeds threshold")
        return None
