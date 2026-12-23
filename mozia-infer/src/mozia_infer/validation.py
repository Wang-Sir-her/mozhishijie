"""Validate benchmark output and archived files independently of CLI output."""

import json
import math
import zipfile
import zlib
from pathlib import Path

import yaml

from .artifacts import MANIFEST_NAME, digest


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
        for i in range(len(settings["load"]["stages"])):
            stages.append(
                read_metrics(
                    directory / f"{prefix}stage_{i}_lifecycle_metrics.json",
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
        if any(
            group["errors"] for group in [checks["global"], *checks["reports"].values()]
        ):
            raise ValueError("engine reported validation errors")
    return summary | {"stages": stages}


def _verify_files(archive: zipfile.ZipFile) -> list[str]:
    names = set(archive.namelist())
    if len(names) != len(archive.infolist()):
        return ["duplicate archive entries"]
    manifest = json.loads(archive.read(MANIFEST_NAME))
    if manifest["schema_version"] != 1 or not isinstance(manifest["files"], list):
        return ["invalid archive manifest"]
    expected = {MANIFEST_NAME}
    errors = []
    for entry in manifest["files"]:
        name = entry["path"]
        if (
            not isinstance(name, str)
            or name in expected
            or "\\" in name
            or ":" in name
            or any(p in {"", ".", ".."} for p in name.split("/"))
        ):
            return ["invalid or duplicate manifest entry"]
        expected.add(name)
        if name not in names:
            errors.append(f"missing file: {name}")
            continue
        if archive.getinfo(name).file_size != entry["size"]:
            errors.append(f"size mismatch: {name}")
        with archive.open(name) as stream:
            if digest(stream) != entry["sha256"]:
                errors.append(f"sha256 mismatch: {name}")
    errors.extend(
        f"unexpected file: {name}"
        for name in sorted(names - expected)
        if not name.endswith("/")
    )
    return errors


def verify_archive(archive_path: str | Path) -> tuple[bool, list[str]]:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            errors = _verify_files(archive)
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        zipfile.BadZipFile,
        RuntimeError,
        zlib.error,
        EOFError,
    ) as exc:
        return False, [f"invalid archive or manifest: {exc}"]
    return not errors, errors


def report_issues(results, fmt):
    issues = []
    for item in results:
        if item.status != "passed":
            issues.append(f"{item.test_type}: {item.error}")
            continue
        folder = Path(item.output_directory)
        try:
            parse = yaml.safe_load if fmt == "yaml" else json.loads
            saved = parse((folder / f"run-summary.{fmt}").read_text(encoding="utf-8"))
            if saved != item.to_dict():
                issues.append(f"{item.test_type}: inconsistent run summary")
            if item.test_type == "accept":
                report = parse(
                    (folder / f"acceptance-report.{fmt}").read_text(encoding="utf-8")
                )
                checks = report["checks"]
                if (
                    not report["passed"]
                    or not checks
                    or not all(c["status"] == "pass" for c in checks)
                ):
                    issues.append("inconsistent acceptance report")
            else:
                summary = json.loads(
                    (folder / "performance-summary.json").read_text(encoding="utf-8")
                )
                if (
                    item.return_code != 0
                    or summary["status"] != "passed"
                    or not summary["cases"]
                    or len(summary["cases"]) != summary["planned"]
                ):
                    issues.append(f"{item.test_type}: inconsistent performance result")
        except (OSError, KeyError, ValueError, TypeError, yaml.YAMLError) as exc:
            issues.append(f"{item.test_type}: invalid result ({type(exc).__name__})")
    return issues
