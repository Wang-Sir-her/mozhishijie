import os
import re
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .models import (
    ConfigError,
    ExecutionConfig,
    MoziaConfig,
    OutputConfig,
    TargetConfig,
    TestConfig,
)
from .validate import (
    APIS,
    SERVERS,
    boolean,
    integer,
    keys,
    mapping,
    positive,
    string,
    validate_options,
)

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


def _target(raw: dict) -> TargetConfig:
    target_raw = mapping(raw.get("target", {}), "target")
    keys(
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
        base_url=string(
            target_raw.get("base_url", TargetConfig.base_url), "target.base_url", True
        ),
        model=string(target_raw.get("model", ""), "target.model") or "",
        api_type=string(target_raw.get("api_type", "chat"), "target.api_type", True),
        server_type=string(
            target_raw.get("server_type", "vllm"), "target.server_type", True
        ),
        tokenizer=string(target_raw.get("tokenizer"), "target.tokenizer"),
        api_key=string(target_raw.get("api_key"), "target.api_key"),
        context_length=integer(
            target_raw["context_length"], "target.context_length", 32
        )
        if target_raw.get("context_length") is not None
        else None,
        verify_tls=boolean(target_raw.get("verify_tls", True), "target.verify_tls"),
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
    return target


def _execution(raw: dict) -> ExecutionConfig:
    execution_raw = mapping(raw.get("execution", {}), "execution")
    keys(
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
        mapping(execution_raw.get("env", {}), "execution.env"),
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
    accelerator = string(
        execution_raw.get("accelerator_type", "auto"),
        "execution.accelerator_type",
        True,
    ).lower()
    if accelerator not in {"auto", "nvidia", "amd", "ppu"}:
        raise ConfigError("execution.accelerator_type must be auto, nvidia, amd or ppu")
    hardware_python = execution_raw.get("hardware_python")
    if hardware_python is not None:
        string(hardware_python, "execution.hardware_python", True)
    count = execution_raw.get("min_device_count")
    memory = execution_raw.get("min_device_memory_gib")
    return ExecutionConfig(
        string(
            execution_raw.get("inference_perf_command", "inference-perf"),
            "execution.inference_perf_command",
            True,
        ),
        integer(
            execution_raw.get("timeout_seconds", 3600), "execution.timeout_seconds", 1
        ),
        require_gpu=boolean(
            execution_raw.get("require_gpu", False), "execution.require_gpu"
        ),
        accelerator_type=accelerator,
        hardware_python=hardware_python,
        min_device_count=integer(count, "execution.min_device_count", 1)
        if count is not None
        else None,
        min_device_memory_gib=positive(memory, "execution.min_device_memory_gib")
        if memory is not None
        else None,
        require_linux=boolean(
            execution_raw.get("require_linux", False), "execution.require_linux"
        ),
        probe_target=boolean(
            execution_raw.get("probe_target", True), "execution.probe_target"
        ),
        extra_args=tuple(args),
        env=dict(env),
    )


def _tests(raw: dict, target: TargetConfig) -> dict[str, TestConfig]:
    from ..registry import test_types

    names = test_types()
    tests_raw = mapping(raw.get("tests", {}), "tests")
    unknown = sorted(map(str, set(tests_raw) - set(names)))
    if unknown:
        raise ConfigError(f"tests contains unknown test type(s): {', '.join(unknown)}")
    tests = {}
    for name in names:
        item = mapping(tests_raw.get(name, {}), f"tests.{name}")
        keys(item, {"enabled", "inference_perf", "options"}, f"tests.{name}")
        perf = item.get("inference_perf", {})
        if not isinstance(perf, dict):
            raise ConfigError(f"tests.{name}.inference_perf must be a mapping")
        enabled = boolean(
            item.get(
                "enabled", name in tests_raw or (not tests_raw and name == "accept")
            ),
            f"tests.{name}.enabled",
        )
        options = mapping(item.get("options", {}), f"tests.{name}.options")
        validate_options(name, options, perf, target, enabled)
        tests[name] = TestConfig(enabled=enabled, inference_perf=perf, options=options)
    return tests


def _output(raw: dict) -> OutputConfig:
    output_raw = mapping(raw.get("output", {}), "output")
    keys(output_raw, {"directory", "format", "keep_raw", "archive"}, "output")
    output_format = string(output_raw.get("format", "json"), "output.format", True)
    if output_format not in {"json", "yaml"}:
        raise ConfigError("output.format must be json or yaml")
    return OutputConfig(
        string(
            output_raw.get("directory", "./results/{timestamp}"),
            "output.directory",
            True,
        ),
        output_format,
        boolean(output_raw.get("keep_raw", True), "output.keep_raw"),
        boolean(output_raw.get("archive", True), "output.archive"),
    )


def _parse(raw: dict[str, Any]) -> MoziaConfig:
    keys(
        raw, {"version", "project", "target", "execution", "tests", "output"}, "config"
    )
    version = integer(raw.get("version", 1), "version", 1)
    if version != 1:
        raise ConfigError("version must be 1")
    project = string(raw.get("project", "mozia-infer"), "project", True)
    target = _target(raw)
    return MoziaConfig(
        version, project, target, _execution(raw), _tests(raw, target), _output(raw)
    )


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
        raw = mapping({} if loaded is None else loaded, "config")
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
    )
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as stream:
        yaml.safe_dump(example.to_dict(), stream, allow_unicode=True, sort_keys=False)
