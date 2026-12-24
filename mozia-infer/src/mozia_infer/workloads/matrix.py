import math
from itertools import product

from ..core.models import ConfigError
from .common import Strategy, axis, check_concurrency, check_data, concurrent, fixed


class Matrix(Strategy):
    options = frozenset({"input_tokens", "output_tokens", "concurrency", "requests"})

    def validate(self, options, perf, target, enabled):
        if "stages" in perf.get("load", {}):
            return
        check_data(perf)
        check_concurrency(options, perf)
        axis(options, "input_tokens")
        axis(options, "output_tokens")
        if (
            enabled
            and target.context_length
            and max(options.get("input_tokens", [128]))
            + max(options.get("output_tokens", [32]))
            > target.context_length
        ):
            raise ConfigError("matrix exceeds target.context_length")
        if (
            math.prod(
                len(options.get(key, [1]))
                for key in ("input_tokens", "output_tokens", "concurrency")
            )
            > 10000
        ):
            raise ConfigError("too many matrix cases")

    def build_plans(self, config, options, cwd, root):
        for inputs, outputs, level in product(
            options.get("input_tokens", [128]),
            options.get("output_tokens", [32]),
            options.get("concurrency", [1]),
        ):
            data = {
                "type": "random",
                "input_distribution": fixed(inputs),
                "output_distribution": fixed(outputs),
            }
            yield (
                {
                    "input_tokens": inputs,
                    "output_tokens": outputs,
                    "concurrency": level,
                },
                {"load": concurrent(level, options), "data": data},
            )

    def continue_after_failure(self, record):
        return True
