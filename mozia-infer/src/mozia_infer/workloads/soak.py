import math
from ..analysis.soak import split_windows, evaluate
from ..core.models import ConfigError
from ..core.checks import boolean, fraction, positive
from ..core.results import ErrorType, failure
from .common import Strategy, constant


class Soak(Strategy):
    options = frozenset({'continuous','min_load',"rate", "seconds", "window_seconds", "max_drift"})

    def validate(self, options, perf, target, enabled):
        continuous = boolean(options.get('continuous',False),'continuous')
        if 'min_load' in options and not continuous:
            raise ConfigError('min_load requires continuous mode')
        fraction(options.get('min_load',.95),'min_load')
        if continuous and 'request_lifecycle' in perf.get('report',{}):
            raise ConfigError('continuous soak owns request_lifecycle')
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
        if options.get('continuous'):
            rate = options.get('rate',1)
            yield {'rate':rate, 'seconds':remaining}, {'load':constant(rate,remaining)}
            return
        while remaining:
            seconds = min(remaining, options.get("window_seconds", 30))
            yield (
                {"seconds": seconds, "rate": options.get("rate", 1)},
                {"load": constant(options.get("rate", 1), seconds)},
            )
            remaining -= seconds

    def evaluate(self, config, options, summary, failed):
        return evaluate(options, summary, failed)
