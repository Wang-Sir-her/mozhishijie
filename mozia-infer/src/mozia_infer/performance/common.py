"""Shared contract and load primitives for inference-perf workloads."""

from collections.abc import Iterator
from pathlib import Path

from ..config import ConfigError, MoziaConfig, TargetConfig
from ..config.validate import positive

Plan = tuple[dict, dict]


class Strategy:
    options: frozenset[str] = frozenset()
    require_goodput = False
    block_on_failure = False

    def validate(
        self, options: dict, perf: dict, target: TargetConfig, enabled: bool
    ) -> None:
        """Check workload-specific options before any engine process runs."""

    def build_plans(
        self, config: MoziaConfig, options: dict, cwd: Path, root: Path
    ) -> Iterator[Plan]:
        """Yield case parameters and the corresponding engine configuration."""
        raise NotImplementedError

    def report_options(self, options: dict) -> dict:
        return {}

    def meets_threshold(self, metrics: dict, options: dict) -> bool:
        return metrics["successes"] > 0 and metrics["error_rate"] <= options.get(
            "max_error_rate", 0.01
        )

    def continue_after_failure(self, record: dict) -> bool:
        return False

    def evaluate(
        self, config: MoziaConfig, options: dict, summary: dict, failed: dict | None
    ) -> dict | None:
        """Add aggregate metrics and return the failure to report, if any."""
        return failed


def check_data(perf):
    if set(perf.get("data", {})) & {
        "type",
        "input_distribution",
        "output_distribution",
        "trace",
    }:
        raise ConfigError("generated matrix/replay controls data distributions")


def axis(options, key):
    if key not in options:
        return
    values = options[key]
    if not isinstance(values, list) or not values:
        raise ConfigError(f"{key} must be a non-empty list")
    for value in values:
        positive(value, key, key != "rates")
    if len(set(values)) != len(values) or (key == "rates" and sorted(values) != values):
        raise ConfigError("use distinct matrix axes and increasing rates")


def check_concurrency(options, perf):
    axis(options, "concurrency")
    if perf.get("load", {}).get("num_workers") == 0:
        raise ConfigError("concurrent loads need at least one worker")
    if "requests" in options:
        positive(options["requests"], "requests", True)
        if options["requests"] < max(options.get("concurrency", [1])):
            raise ConfigError("requests must cover peak concurrency")


def check_rates(options):
    axis(options, "rates")
    seconds = positive(options.get("seconds", 10), "seconds", True)
    if min(options.get("rates", [1])) * seconds < 1:
        raise ConfigError("rate and seconds schedule zero requests")


def fixed(length):
    return {"type": "fixed", "min": length, "max": length, "mean": length, "std_dev": 0}


def concurrent(level, options):
    return {
        "type": "concurrent",
        "stages": [
            {
                "concurrency_level": level,
                "num_requests": options.get("requests", max(8, level)),
            }
        ],
    }


def constant(rate, seconds):
    return {"type": "constant", "stages": [{"rate": rate, "duration": seconds}]}
