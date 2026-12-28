from ..core.models import ConfigError
from ..core.checks import fraction, keys, mapping, positive
from .common import Strategy, check_concurrency, check_rates, concurrent, constant
from .sweep import SWEEP_OPTIONS, validate_sweep


class Capacity(Strategy):
    options = frozenset(
        {"rates", "concurrency", "requests", "seconds", "slo", "min_attainment"}
    ) | SWEEP_OPTIONS
    require_goodput = True

    def blocks(self, test):
        return 'sweep' in test.inference_perf.get('load', {})

    def validate(self, options, perf, target, enabled):
        if 'sweep' in perf.get('load', {}):
            validate_sweep(options, perf)
            return
        if SWEEP_OPTIONS.intersection(options):
            raise ConfigError('sweep options require load.sweep')
        if "stages" in perf.get("load", {}):
            return
        if "goodput" in perf.get("report", {}):
            raise ConfigError("set capacity thresholds using options.slo")
        if "concurrency" in options:
            if "rates" in options or "seconds" in options:
                raise ConfigError(
                    "use rates with seconds, or concurrency with requests"
                )
            check_concurrency(options, perf)
        else:
            if "requests" in options:
                raise ConfigError("requests requires concurrency")
            check_rates(options)
        fraction(options.get("min_attainment", 0.99), "min_attainment")
        if "slo" in options:
            slo = mapping(options["slo"], "slo")
            keys(slo, {"ttft", "tpot", "itl", "ntpot", "request_latency"}, "slo")
            if not slo:
                raise ConfigError("slo must specify thresholds in seconds")
            for metric, limit in slo.items():
                positive(limit, metric)

    def build_plans(self, config, options, cwd, root):
        if "concurrency" in options:
            for level in options["concurrency"]:
                yield {"concurrency": level}, {"load": concurrent(level, options)}
        else:
            for rate in options.get("rates", [1, 2]):
                yield (
                    {"rate": rate},
                    {"load": constant(rate, options.get("seconds", 10))},
                )

    def report_options(self, options):
        return {
            "goodput": {"constraints": options.get("slo", {"ttft": 2.0, "tpot": 0.1})}
        }

    def meets_threshold(self, metrics, options):
        return super().meets_threshold(metrics, options) and metrics.get(
            "attainment", 0
        ) >= options.get("min_attainment", 0.99)

    def continue_after_failure(self, record):
        return bool(record.get("metrics"))

    def evaluate(self, config, options, summary, failed):
        records = summary["cases"]
        feasible = [r["parameters"] for r in records if r.get("meets_threshold")]
        summary["qualified_levels"] = feasible
        summary["max_qualified"] = max(
            feasible, key=lambda x: x.get("rate", x.get("concurrency", 0)), default=None
        )
        if not records[-1].get("metrics"):
            return records[-1]
        return None if feasible else failed
