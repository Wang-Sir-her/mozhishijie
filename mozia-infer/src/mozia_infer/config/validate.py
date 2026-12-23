"""Shared validation primitives and engine invariants."""

import math
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from typing import Any

from .models import ConfigError


def mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be a mapping")
    return value


def keys(value: Mapping[str, Any], allowed: AbstractSet[str], path: str) -> None:
    unknown = sorted(map(str, set(value) - allowed))
    if unknown:
        raise ConfigError(f"{path} contains unknown key(s): {', '.join(unknown)}")


def string(value: Any, path: str, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        raise ConfigError(f"{path} must be a non-empty string")
    return value


def boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{path} must be a boolean")
    return value


def integer(value: Any, path: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ConfigError(f"{path} must be an integer >= {minimum}")
    return value


APIS = {
    "completion",
    "chat",
    "anthropic_messages",
    "responses",
    "embeddings",
    "rerank",
    "sglang_generate",
    "ollama_generate",
    "ollama_chat",
    "audio_transcription",
    "audio_translation",
    "vllm_generate",
    "tgi_generate",
    "vllm_generative_scoring",
}
SERVERS = {"vllm", "sglang", "tgi", "ollama", "mock"}


def positive(value, path, require_integer=False):
    if require_integer:
        return integer(value, path, 1)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ConfigError(f"{path} must be a positive number")
    return value


def validate_engine(perf: dict, path: str):
    keys(
        perf,
        {
            "api",
            "server",
            "data",
            "load",
            "metrics",
            "tokenizer",
            "report",
            "circuit_breakers",
            "observability",
            "storage",
        },
        path,
    )
    for section, value in perf.items():
        if section != "circuit_breakers":
            mapping(value, f"{path}.{section}")
    keys(
        perf.get("server", {}),
        {"api_key", "ignore_eos", "cert_path", "key_path", "wait_for", "wait_timeout"},
        path + ".server",
    )
    if (
        string(perf.get("api", {}).get("type", "chat"), path + ".api.type", True)
        not in APIS
    ):
        raise ConfigError(f"{path}.api.type unsupported")
    storage = perf.get("storage", {})
    keys(storage, {"local_storage"}, path + ".storage")
    local = mapping(storage.get("local_storage", {}), path + ".local_storage")
    prefix = local.get("report_file_prefix") or ""
    if not isinstance(prefix, str) or any(c in prefix for c in "/\\:"):
        raise ConfigError("report_file_prefix must be a filename prefix")
    lifecycle = mapping(
        perf.get("report", {}).get("request_lifecycle", {}), path + ".request_lifecycle"
    )
    if lifecycle.get("summary", True) is not True:
        raise ConfigError("summary is required for result validation")
    load = perf.get("load", {})
    if "num_workers" in load:
        integer(load["num_workers"], "load.num_workers")
    if "stages" in load:
        stages = load["stages"]
        if not isinstance(stages, list) or not stages:
            raise ConfigError("load.stages must be a non-empty list")
        for stage in stages:
            mapping(stage, "stage")
            for key in ("duration", "num_requests", "rate", "concurrency_level"):
                if key in stage and not isinstance(stage[key], str):
                    positive(stage[key], key, key != "rate")


def fraction(value, key):
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise ConfigError(f"{key} must be a fraction in [0,1]")


def validate_options(name, options, perf, target, enabled):
    from ..registry import PERFORMANCE_TESTS, validate_acceptance

    path = f"tests.{name}"
    if name == "accept":
        validate_acceptance(options, perf, target)
        return
    strategy = PERFORMANCE_TESTS[name]
    keys(options, strategy.options | {"max_error_rate"}, path + ".options")
    validate_engine(perf, path + ".inference_perf")
    fraction(options.get("max_error_rate", 0.01), "max_error_rate")
    load = perf.get("load", {})
    native = "stages" in load
    if native and set(options) - {"max_error_rate"}:
        raise ConfigError("choose native stages or generated workload options")
    if not native and {"type", "trace"}.intersection(load):
        raise ConfigError("custom load type or trace requires native stages")
    if native and load.get("type") == "concurrent" and load.get("num_workers") == 0:
        raise ConfigError("concurrent loads need at least one worker")
    strategy.validate(options, perf, target, enabled)
