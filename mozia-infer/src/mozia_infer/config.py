import math
import os
import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

TEST_TYPES = ("accept", "matrix", "capacity", "stress", "soak", "replay")


@dataclass(frozen=True)
class TargetConfig:
    base_url: str = "http://127.0.0.1:8000"
    model: str = ""
    api_type: str = "chat"
    server_type: str = "vllm"
    tokenizer: str | None = None
    verify_tls: bool = True
    api_key: str | None = field(default=None, repr=False)
    context_length: int | None = None


@dataclass(frozen=True)
class ExecutionConfig:
    inference_perf_command: str = "inference-perf"
    timeout_seconds: int = 3600
    require_gpu: bool = False
    require_linux: bool = False
    probe_target: bool = True
    extra_args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    accelerator_type: str = "auto"
    min_device_count: int | None = None
    min_device_memory_gib: float | None = None
    hardware_python: str | None = None


@dataclass(frozen=True)
class TestConfig:
    enabled: bool = True
    options: dict[str, Any] = field(default_factory=dict)
    inference_perf: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OutputConfig:
    directory: str = "./results/{timestamp}"
    format: str = "json"
    keep_raw: bool = True
    archive: bool = True


@dataclass(frozen=True)
class MoziaConfig:
    version: int = 1
    project: str = "mozia-infer"
    target: TargetConfig = field(default_factory=TargetConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    tests: dict[str, TestConfig] = field(
        default_factory=lambda: {
            name: TestConfig(enabled=name == "accept") for name in TEST_TYPES
        }
    )
    output: OutputConfig = field(default_factory=OutputConfig)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["execution"]["extra_args"] = list(self.execution.extra_args)
        return data


class ConfigError(ValueError):
    pass


_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(f"environment variable {name!r} is not set")

        return _ENV.sub(replace, value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def merge_config(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        result[key] = (
            merge_config(result[key], value)
            if isinstance(value, Mapping) and isinstance(result.get(key), dict)
            else deepcopy(value)
        )
    return result


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must be a mapping")
    return value


def _keys(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(map(str, set(value) - allowed))
    if unknown:
        raise ConfigError(f"{path} contains unknown key(s): {', '.join(unknown)}")


def _string(value: Any, path: str, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        raise ConfigError(f"{path} must be a non-empty string")
    return value


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{path} must be a boolean")
    return value


def _integer(value: Any, path: str, minimum: int = 0) -> int:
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
CHECKS = {
    "tools",
    "multimodal",
    "thinking",
    "repetition",
    "context",
    "structured",
    "isolation",
    "recovery",
}
OPTIONS = {
    "accept": {
        "checks",
        "media",
        "expected_text",
        "parallel",
        "max_tokens",
        "thinking_parameter",
    },
    "matrix": {"input_tokens", "output_tokens", "concurrency", "requests"},
    "capacity": {
        "rates",
        "concurrency",
        "requests",
        "seconds",
        "slo",
        "min_attainment",
    },
    "stress": {"rates", "seconds", "max_rate", "recovery_seconds"},
    "soak": {"rate", "seconds", "window_seconds", "max_drift"},
    "replay": {"file", "speed", "interval_ms"},
}
SECRET = re.compile(
    r"api[_-]?key|password|secret|authorization|credential|^token$|[_-](token|key)$|headers|cookie|^env$|extra_args|inference_perf_command",
    re.IGNORECASE,
)


def redact(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key == "env" and isinstance(item, dict):
                result[key] = dict.fromkeys(item, "***")
            elif (
                key == "inference_perf_command"
                and isinstance(item, str)
                and not any(c.isspace() for c in item)
            ):
                result[key] = item
            elif item and SECRET.search(str(key)):
                result[key] = "***"
            else:
                result[key] = redact(item)
        return result
    if isinstance(value, (list, tuple)):
        return [redact(x) for x in value]
    return value


def _positive(value, path, integer=False):
    if integer:
        return _integer(value, path, 1)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ConfigError(f"{path} must be a positive number")
    return value


def _validate_engine(perf: dict, path: str):
    _keys(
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
            _mapping(value, f"{path}.{section}")
    _keys(
        perf.get("server", {}),
        {"api_key", "ignore_eos", "cert_path", "key_path", "wait_for", "wait_timeout"},
        path + ".server",
    )
    if (
        _string(perf.get("api", {}).get("type", "chat"), path + ".api.type", True)
        not in APIS
    ):
        raise ConfigError(f"{path}.api.type unsupported")
    storage = perf.get("storage", {})
    _keys(storage, {"local_storage"}, path + ".storage")
    local = _mapping(storage.get("local_storage", {}), path + ".local_storage")
    prefix = local.get("report_file_prefix") or ""
    if not isinstance(prefix, str) or any(c in prefix for c in "/\\:"):
        raise ConfigError("report_file_prefix must be a filename prefix")
    lifecycle = _mapping(
        perf.get("report", {}).get("request_lifecycle", {}), path + ".request_lifecycle"
    )
    if lifecycle.get("summary", True) is not True:
        raise ConfigError("summary is required for result validation")
    load = perf.get("load", {})
    if "num_workers" in load:
        _integer(load["num_workers"], "load.num_workers")
    if "stages" in load:
        stages = load["stages"]
        if not isinstance(stages, list) or not stages:
            raise ConfigError("load.stages must be a non-empty list")
        for stage in stages:
            _mapping(stage, "stage")
            for key in ("duration", "num_requests", "rate", "concurrency_level"):
                if key in stage and not isinstance(stage[key], str):
                    _positive(stage[key], key, key != "rate")


def validate_options(name, options, perf, target, enabled):
    path = f"tests.{name}"
    allowed = OPTIONS[name] if name == "accept" else OPTIONS[name] | {"max_error_rate"}
    _keys(options, allowed, path + ".options")
    _validate_engine(perf, path + ".inference_perf")
    if name == "accept":
        if perf:
            raise ConfigError(
                "accept uses options.checks instead of inference_perf settings"
            )
        checks = options.get("checks", [])
        if (
            not isinstance(checks, list)
            or any(not isinstance(x, str) or x not in CHECKS for x in checks)
            or len(set(checks)) != len(checks)
        ):
            raise ConfigError("accept.checks requires distinct supported names")
        if "context" in checks and not target.context_length:
            raise ConfigError("context requires target.context_length")
        if "multimodal" in checks:
            _string(options.get("media"), "media", True)
        if "expected_text" in options:
            _string(options["expected_text"], "expected_text", True)
        if not 2 <= _integer(options.get("parallel", 3), "parallel") <= 32:
            raise ConfigError("parallel must be 2..32")
        _integer(options.get("max_tokens", 256), "max_tokens", 1)
        if options.get("thinking_parameter", "auto") not in (
            "auto",
            "enable_thinking",
            "thinking",
        ):
            raise ConfigError(
                "accept.thinking_parameter must be auto, enable_thinking or thinking"
            )
        return
    load = perf.get("load", {})
    native = "stages" in load
    if native and set(options) - {"max_error_rate"}:
        raise ConfigError("choose native stages or generated workload options")
    if not native and {"type", "trace"}.intersection(load):
        raise ConfigError("custom load type or trace requires native stages")
    if (
        not native
        and name in {"matrix", "replay"}
        and set(perf.get("data", {}))
        & {"type", "input_distribution", "output_distribution", "trace"}
    ):
        raise ConfigError("generated matrix/replay controls data distributions")
    if name == "capacity" and not native:
        if "goodput" in perf.get("report", {}):
            raise ConfigError("set capacity thresholds using options.slo")
        if ("concurrency" in options and "seconds" in options) or (
            "concurrency" not in options and "requests" in options
        ):
            raise ConfigError("use rates with seconds, or concurrency with requests")
    concurrent = (
        load.get("type") == "concurrent"
        if native
        else (name == "matrix" or "concurrency" in options)
    )
    if concurrent and load.get("num_workers") == 0:
        raise ConfigError("concurrent loads need at least one worker")
    if name == "stress" and native:
        if len(load["stages"]) > 1:
            raise ConfigError(
                "use stress.options.rates for multiple levels so thresholds can stop escalation"
            )
        for stage in load["stages"]:
            if (
                load.get("type", "constant") != "constant"
                or _positive(stage.get("rate"), "stress.rate") > 4
            ):
                raise ConfigError(
                    "use stress.options for rates over 4 or custom limits"
                )
    if (
        name == "replay"
        and native
        and (load.get("type") != "trace_replay" or not load.get("trace"))
    ):
        raise ConfigError("native replay needs load.type=trace_replay and load.trace")
    if name == "replay" and enabled and not native:
        _string(options.get("file"), "replay.file", True)
    if "interval_ms" in options and "speed" in options:
        raise ConfigError("choose replay speed or fixed interval_ms")
    if "rates" in options and "concurrency" in options:
        raise ConfigError("choose rates or concurrency")
    for key, v in options.items():
        if key in {"input_tokens", "output_tokens", "concurrency", "rates"}:
            if not isinstance(v, list) or not v:
                raise ConfigError(f"{key} must be a non-empty list")
            for x in v:
                _positive(x, key, key != "rates")
            if len(set(v)) != len(v) or (key == "rates" and sorted(v) != v):
                raise ConfigError("use distinct matrix axes and increasing rates")
        elif key == "slo":
            _keys(
                _mapping(v, "slo"),
                {"ttft", "tpot", "itl", "ntpot", "request_latency"},
                "slo",
            )
            if not v:
                raise ConfigError("slo must specify thresholds in seconds")
            for metric, limit in v.items():
                _positive(limit, metric)
        elif key in {"max_error_rate", "min_attainment", "max_drift"}:
            if type(v) not in (float, int) or not 0 <= v <= 1:
                raise ConfigError(f"{key} must be a fraction in [0,1]")
        elif key == "file":
            _string(v, "replay.file", True)
        else:
            _positive(v, key, key in {"requests", "seconds", "window_seconds"})
    if options.get("requests", max(options.get("concurrency", [1]))) < max(
        options.get("concurrency", [1])
    ):
        raise ConfigError("requests must cover peak concurrency")
    if (
        name == "matrix"
        and target.context_length
        and enabled
        and not native
        and max(options.get("input_tokens", [128]))
        + max(options.get("output_tokens", [32]))
        > target.context_length
    ):
        raise ConfigError("matrix exceeds target.context_length")
    if name == "stress" and max(options.get("rates", [1, 2, 4])) > options.get(
        "max_rate", 4
    ):
        raise ConfigError("stress exceeds max_rate")
    if (
        not native
        and name in {"capacity", "stress"}
        and "concurrency" not in options
        and min(options.get("rates", [1])) * options.get("seconds", 10) < 1
    ):
        raise ConfigError("rate and seconds schedule zero requests")
    if name == "soak" and not native:
        window = options.get("window_seconds", 30)
        if options.get("rate", 1) * (options.get("seconds", 60) % window or window) < 1:
            raise ConfigError("final soak window schedules zero requests")
    if (
        name == "soak"
        and math.ceil(options.get("seconds", 60) / options.get("window_seconds", 30))
        > 10000
    ):
        raise ConfigError("too many soak windows")
    if (
        name == "matrix"
        and math.prod(
            len(options.get(k, [1]))
            for k in ("input_tokens", "output_tokens", "concurrency")
        )
        > 10000
    ):
        raise ConfigError("too many matrix cases")


def _parse(raw: dict[str, Any]) -> MoziaConfig:
    _keys(
        raw, {"version", "project", "target", "execution", "tests", "output"}, "config"
    )
    version = _integer(raw.get("version", 1), "version", 1)
    if version != 1:
        raise ConfigError("version must be 1")
    project = _string(raw.get("project", "mozia-infer"), "project", True)
    target_raw = _mapping(raw.get("target", {}), "target")
    _keys(
        target_raw,
        {
            "base_url",
            "model",
            "api_type",
            "server_type",
            "tokenizer",
            "verify_tls",
            "api_key",
            "context_length",
        },
        "target",
    )
    target = TargetConfig(
        base_url=_string(
            target_raw.get("base_url", TargetConfig.base_url), "target.base_url", True
        ),
        model=_string(target_raw.get("model", ""), "target.model") or "",
        api_type=_string(target_raw.get("api_type", "chat"), "target.api_type", True),
        server_type=_string(
            target_raw.get("server_type", "vllm"), "target.server_type", True
        ),
        tokenizer=_string(target_raw.get("tokenizer"), "target.tokenizer"),
        api_key=_string(target_raw.get("api_key"), "target.api_key"),
        context_length=_integer(
            target_raw["context_length"], "target.context_length", 32
        )
        if target_raw.get("context_length") is not None
        else None,
        verify_tls=_boolean(target_raw.get("verify_tls", True), "target.verify_tls"),
    )
    if not target.base_url.startswith(("http://", "https://")):
        raise ConfigError("target.base_url must start with http:// or https://")
    try:
        url = urlsplit(target.base_url)
        if (
            not url.hostname
            or url.port == 0
            or url.username is not None
            or url.query
            or url.fragment
            or any(c.isspace() for c in target.base_url)
        ):
            raise ValueError
    except ValueError as exc:
        raise ConfigError(
            "target.base_url must be an HTTP(S) endpoint without credentials, query or fragment"
        ) from exc
    if target.api_key and (
        not target.api_key.isascii() or any(ord(c) < 32 for c in target.api_key)
    ):
        raise ConfigError("target.api_key must be a valid HTTP header value")
    if target.api_type not in APIS or target.server_type not in SERVERS:
        raise ConfigError("unsupported target.api_type or target.server_type")
    execution_raw = _mapping(raw.get("execution", {}), "execution")
    _keys(
        execution_raw,
        {
            "inference_perf_command",
            "timeout_seconds",
            "extra_args",
            "env",
            "require_gpu",
            "accelerator_type",
            "min_device_count",
            "min_device_memory_gib",
            "hardware_python",
            "require_linux",
            "probe_target",
        },
        "execution",
    )
    args, env = (
        execution_raw.get("extra_args", []),
        _mapping(execution_raw.get("env", {}), "execution.env"),
    )
    if not isinstance(args, list) or any(not isinstance(item, str) for item in args):
        raise ConfigError("execution.extra_args must be a list of strings")
    if any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in env.items()
    ):
        raise ConfigError("execution.env must map strings to strings")
    if any(
        arg.split("=")[0] in {"-c", "--config_file", "-a", "--analyze"}
        or arg.startswith(
            (
                "--storage.",
                "--server.",
                "--report.",
                "--load.",
                "--data.",
                "--api.",
                "--tokenizer.",
            )
        )
        for arg in args
    ):
        raise ConfigError(
            "use tests.<type>.inference_perf for engine settings, not execution.extra_args"
        )
    accelerator = _string(
        execution_raw.get("accelerator_type", "auto"),
        "execution.accelerator_type",
        True,
    ).lower()
    if accelerator not in {"auto", "nvidia", "amd", "ppu"}:
        raise ConfigError("execution.accelerator_type must be auto, nvidia, amd or ppu")
    hardware_python = execution_raw.get("hardware_python")
    if hardware_python is not None:
        _string(hardware_python, "execution.hardware_python", True)
    count = execution_raw.get("min_device_count")
    memory = execution_raw.get("min_device_memory_gib")
    execution = ExecutionConfig(
        _string(
            execution_raw.get("inference_perf_command", "inference-perf"),
            "execution.inference_perf_command",
            True,
        ),
        _integer(
            execution_raw.get("timeout_seconds", 3600), "execution.timeout_seconds", 1
        ),
        require_gpu=_boolean(
            execution_raw.get("require_gpu", False), "execution.require_gpu"
        ),
        accelerator_type=accelerator,
        hardware_python=hardware_python,
        min_device_count=_integer(count, "execution.min_device_count", 1)
        if count is not None
        else None,
        min_device_memory_gib=_positive(memory, "execution.min_device_memory_gib")
        if memory is not None
        else None,
        require_linux=_boolean(
            execution_raw.get("require_linux", False), "execution.require_linux"
        ),
        probe_target=_boolean(
            execution_raw.get("probe_target", True), "execution.probe_target"
        ),
        extra_args=tuple(args),
        env=dict(env),
    )
    tests_raw = _mapping(raw.get("tests", {}), "tests")
    unknown = sorted(map(str, set(tests_raw) - set(TEST_TYPES)))
    if unknown:
        raise ConfigError(f"tests contains unknown test type(s): {', '.join(unknown)}")
    tests = {}
    for name in TEST_TYPES:
        item = _mapping(tests_raw.get(name, {}), f"tests.{name}")
        _keys(item, {"enabled", "inference_perf", "options"}, f"tests.{name}")
        perf = item.get("inference_perf", {})
        if not isinstance(perf, dict):
            raise ConfigError(f"tests.{name}.inference_perf must be a mapping")
        enabled = _boolean(
            item.get(
                "enabled", name in tests_raw or (not tests_raw and name == "accept")
            ),
            f"tests.{name}.enabled",
        )
        options = _mapping(item.get("options", {}), f"tests.{name}.options")
        validate_options(name, options, perf, target, enabled)
        tests[name] = TestConfig(enabled=enabled, inference_perf=perf, options=options)
    output_raw = _mapping(raw.get("output", {}), "output")
    _keys(output_raw, {"directory", "format", "keep_raw", "archive"}, "output")
    output_format = _string(output_raw.get("format", "json"), "output.format", True)
    if output_format not in {"json", "yaml"}:
        raise ConfigError("output.format must be json or yaml")
    output = OutputConfig(
        _string(
            output_raw.get("directory", "./results/{timestamp}"),
            "output.directory",
            True,
        ),
        output_format,
        _boolean(output_raw.get("keep_raw", True), "output.keep_raw"),
        _boolean(output_raw.get("archive", True), "output.archive"),
    )
    return MoziaConfig(version, project, target, execution, tests, output)


def load_config(
    path: str | Path | None = None, overrides: Mapping[str, Any] | None = None
) -> MoziaConfig:
    raw = {}
    if path is not None:
        source = Path(path)
        if not source.is_file():
            raise ConfigError(f"configuration file does not exist: {source}")
        try:
            loaded = yaml.safe_load(source.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            location = f" at line {mark.line + 1}" if mark else ""
            raise ConfigError(f"invalid YAML in {source}{location}") from exc
        raw = _mapping({} if loaded is None else loaded, "config")
    if overrides:
        raw = merge_config(raw, overrides)
    try:
        return _parse(_expand(raw))  # Validate after expanding environment variables.
    except (OverflowError, RecursionError) as exc:
        raise ConfigError("configuration exceeds size or nesting limits") from exc


def render_config(config: MoziaConfig, timestamp: str | None = None) -> dict[str, Any]:
    data = redact(config.to_dict())
    stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    data["output"]["directory"] = data["output"]["directory"].replace(
        "{timestamp}", stamp
    )
    return data


def write_example_config(path: str | Path) -> None:
    example = MoziaConfig(
        target=TargetConfig(model="Qwen/Qwen3-8B"),
        tests={name: TestConfig(enabled=name == "accept") for name in TEST_TYPES},
    )
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as stream:
        yaml.safe_dump(example.to_dict(), stream, allow_unicode=True, sort_keys=False)
