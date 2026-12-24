import math
import json
from pathlib import Path

def _number(value, label):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError(f"invalid {label}")
    return value


def _count(obj, key):
    count = obj[key]["count"]
    if type(count) is not int or count < 0:
        raise ValueError(f"invalid {key}.count")
    return count


def read_metrics(path: Path, *, streaming=False, capacity=False) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    total = _count(data, "load_summary")
    ok = _count(data, "successes")
    failed = _count(data, "failures")
    cancelled = _count(data, "cancelled") if data.get("cancelled") is not None else 0
    if not total or ok + failed + cancelled != total:
        raise ValueError("inconsistent request counts")
    duration = _number(data["benchmark_time_seconds"], "benchmark_time_seconds")
    if ok and duration <= 0:
        raise ValueError("invalid benchmark duration")
    values = {
        "requests": total,
        "successes": ok,
        "failures": failed,
        "cancelled": cancelled,
        "error_rate": (failed + cancelled) / total,
        "seconds": duration,
    }
    if capacity:
        for field in ('requested_rate', 'achieved_rate', 'send_duration'):
            if data['load_summary'].get(field) is not None:
                values[field] = _number(data['load_summary'][field], field)
    errors = data["failures"].get("by_label", {})
    values["timeouts"] = sum(
        item["count"] for key, item in errors.items() if "timeout" in key.lower()
    )
    if not 0 <= values["timeouts"] <= failed:
        raise ValueError("invalid timeout count")
    if not ok:
        return values
    success = data["successes"]
    for field in ("requests_per_sec", "output_tokens_per_sec"):
        values[field] = _number(success["throughput"][field], field)
    for metric, field in {
        "latency": "request_latency",
        "ttft": "time_to_first_token",
        "tpot": "time_per_output_token",
        "itl": "inter_token_latency",
    }.items():
        stats = success["latency"].get(field)
        if stats is None and metric != "latency" and not streaming:
            continue
        if not isinstance(stats, dict):
            raise TypeError(f"missing {field}")
        for key, value in stats.items():
            _number(value, field + "." + key)
        quantiles = [
            stats[key]
            for key in ("min", "p50", "median", "p90", "p95", "p99", "max")
            if key in stats
        ]
        if quantiles != sorted(quantiles):
            raise ValueError(f"out-of-order percentiles for {field}")
        values[metric] = _number(stats["mean"], field + ".mean")
        for key in ("p95", "p99"):
            if key in stats:
                values[metric + "_" + key] = stats[key]
    if capacity:
        slo = success["goodput_metrics"]
        values["goodput"] = _number(slo["request_goodput"], "request_goodput")
        good = slo["good_requests"]
        if (
            type(good) is not int
            or not 0 <= good <= ok
            or slo.get("submitted_requests", total) != total
        ):
            raise ValueError("invalid SLO request counts")
        values["attainment"] = good / total
        values['good_requests'] = good
        if 'output_token_goodput' in slo:
            values['output_token_goodput'] = _number(slo['output_token_goodput'], 'output_token_goodput')
        percent = slo.get("submitted_attainment_percentage")
        if percent is not None and not math.isclose(
            _number(percent, "attainment"), 100 * good / total, abs_tol=0.01
        ):
            raise ValueError("inconsistent SLO attainment")
    return values


def validate_summary(path: Path) -> str | None:
    try:
        if not read_metrics(path)["successes"]:
            return "performance summary has no successful requests"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return f"missing or invalid performance summary: {path.name}: {exc}"
    return None


def validate_reports(directory: Path, settings: dict, capacity: bool) -> dict:
    local = settings["storage"]["local_storage"]
    prefix = local.get("report_file_prefix") or ""
    lifecycle = settings["report"]["request_lifecycle"]
    streaming = (
        settings["api"].get("streaming")
        and settings["api"]["type"] in {"chat", "completion"}
        and settings["server"]["type"] != "mock"
    )
    summary = read_metrics(
        directory / f"{prefix}summary_lifecycle_metrics.json",
        streaming=streaming,
        capacity=capacity,
    )
    stages = []
    if lifecycle.get("per_stage", True):
        load = settings['load']
        count = load['sweep'].get('num_stages', 5) if 'sweep' in load else len(load['stages'])
        for index in range(count):
            stages.append(
                read_metrics(
                    directory / f"{prefix}stage_{index}_lifecycle_metrics.json",
                    streaming=streaming,
                    capacity=capacity,
                )
            )
        for field in ("requests", "successes", "failures", "cancelled"):
            if sum(stage[field] for stage in stages) != summary[field]:
                raise ValueError(f"stage totals disagree with {field}")
    if (
        lifecycle.get("per_request")
        and not (directory / f"{prefix}per_request_lifecycle_metrics.json").is_file()
    ):
        raise ValueError("missing per-request report")
    engine = directory / f"{prefix}validation.json"
    if engine.exists():
        checks = json.loads(engine.read_text(encoding="utf-8"))
        errors = list(checks['global']['errors'])
        if 'sweep' in settings['load'] and stages:
            expected = {f'{prefix}stage_{index}_lifecycle_metrics.json' for index in range(len(stages))}
            actual = {path.name for path in directory.iterdir() if path.name.startswith(prefix+'stage_')
                      and path.name.endswith('_lifecycle_metrics.json')}
            if expected != actual:
                raise ValueError('unexpected sweep stages')
            message = (f'per-stage report(s) for stage(s) {list(range(len(stages)))} '
                       'but the config declares only 0 stage(s)')
            errors = [error for error in errors if not (error.get('check') == 'cross_report.configured_stages'
                                                        and error.get('message') == message)]
        if errors or any(group['errors'] for group in checks['reports'].values()):
            raise ValueError("engine reported validation errors")
    return summary | {"stages": stages}
