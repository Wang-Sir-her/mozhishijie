import csv
import math
from datetime import datetime, timedelta, timezone

from ..core.models import ConfigError
from ..core.checks import positive, string
from ..core.results import ErrorType, failure
from .common import Strategy, check_data


def _trace(config, options, cwd, dest):
    path = cwd / options["file"]
    start = None
    previous = None
    count = 0
    with (
        path.open(encoding="utf-8-sig", newline="") as src,
        dest.open("w", encoding="utf-8", newline="") as out,
    ):
        writer = csv.writer(out)
        writer.writerow(["TIMESTAMP", "ContextTokens", "GeneratedTokens"])
        for index, row in enumerate(csv.reader(src), 1):
            if index == 1 and row and row[0].lower() == "timestamp":
                if [field.lower() for field in row] != [
                    "timestamp",
                    "contexttokens",
                    "generatedtokens",
                ]:
                    raise ConfigError(
                        "expected TIMESTAMP,ContextTokens,GeneratedTokens header"
                    )
                continue
            try:
                timestamp, input_len, output_len = row
                instant = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if instant.tzinfo:
                    instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
                inputs, outputs = int(input_len), int(output_len)
                if min(inputs, outputs) < 1 or (previous and instant < previous):
                    raise ValueError
                if (
                    config.target.context_length
                    and inputs + outputs > config.target.context_length
                ):
                    raise ValueError
            except (ValueError, OverflowError) as exc:
                raise ConfigError(f"invalid trace row {index}") from exc
            start = start or instant
            previous = instant
            offset = (instant - start) / options.get("speed", 1)
            if "interval_ms" in options:
                offset = timedelta(milliseconds=count * options["interval_ms"])
            writer.writerow(
                [(start + offset).strftime("%Y-%m-%d %H:%M:%S.%f"), inputs, outputs]
            )
            count += 1
    if not count:
        raise ConfigError("empty trace")
    return count, math.floor(offset.total_seconds()) + 1


class Replay(Strategy):
    options = frozenset({"file", "speed", "interval_ms"})

    def validate(self, options, perf, target, enabled):
        load = perf.get("load", {})
        if "stages" in load:
            if load.get("type") != "trace_replay" or not load.get("trace"):
                raise ConfigError(
                    "native replay needs load.type=trace_replay and load.trace"
                )
            return
        check_data(perf)
        if enabled or "file" in options:
            string(options.get("file"), "replay.file", True)
        if "interval_ms" in options and "speed" in options:
            raise ConfigError("choose replay speed or fixed interval_ms")
        for key in ("speed", "interval_ms"):
            if key in options:
                positive(options[key], key)

    def build_plans(self, config, options, cwd, root):
        if "file" not in options:
            raise ConfigError("replay requires options.file or native trace stages")
        trace_file = root / "trace.csv"
        count, duration = _trace(config, options, cwd, trace_file)
        trace = {"file": str(trace_file), "format": "AzurePublicDataset"}
        load = {
            "type": "trace_replay",
            "trace": trace,
            "stages": [{"duration": duration, "rate": count / duration}],
        }
        yield (
            {"rows": count, "seconds": duration},
            {"load": load, "data": {"type": "random", "trace": trace}},
        )

    def evaluate(self, config, options, summary, failed):
        case = summary["cases"][0]
        expected = case["parameters"].get("rows")
        if not failed and expected and case["metrics"]["requests"] != expected:
            return failure(
                ErrorType.VALIDATION, "replayed request count differs from trace"
            )
        return failed
