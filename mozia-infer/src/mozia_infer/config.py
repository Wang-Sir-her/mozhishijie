import os
import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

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


@dataclass(frozen=True)
class ExecutionConfig:
    inference_perf_command: str = "inference-perf"
    timeout_seconds: int = 3600
    extra_args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TestConfig:
    enabled: bool = True
    inference_perf: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OutputConfig:
    directory: str = "./results/{timestamp}"
    format: str = "json"
    keep_raw: bool = True


@dataclass(frozen=True)
class MoziaConfig:
    version: int = 1
    project: str = "mozia-infer"
    target: TargetConfig = field(default_factory=TargetConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    tests: dict[str, TestConfig] = field(
        default_factory=lambda: {name: TestConfig() for name in TEST_TYPES}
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
        {"base_url", "model", "api_type", "server_type", "tokenizer", "verify_tls"},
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
        verify_tls=_boolean(target_raw.get("verify_tls", True), "target.verify_tls"),
    )
    if not target.base_url.startswith(("http://", "https://")):
        raise ConfigError("target.base_url must start with http:// or https://")
    execution_raw = _mapping(raw.get("execution", {}), "execution")
    _keys(
        execution_raw,
        {"inference_perf_command", "timeout_seconds", "extra_args", "env"},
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
    execution = ExecutionConfig(
        _string(
            execution_raw.get("inference_perf_command", "inference-perf"),
            "execution.inference_perf_command",
            True,
        ),
        _integer(
            execution_raw.get("timeout_seconds", 3600), "execution.timeout_seconds", 1
        ),
        tuple(args),
        dict(env),
    )
    tests_raw = _mapping(raw.get("tests", {}), "tests")
    unknown = sorted(map(str, set(tests_raw) - set(TEST_TYPES)))
    if unknown:
        raise ConfigError(f"tests contains unknown test type(s): {', '.join(unknown)}")
    tests = {}
    for name in TEST_TYPES:
        item = _mapping(tests_raw.get(name, {}), f"tests.{name}")
        _keys(item, {"enabled", "inference_perf"}, f"tests.{name}")
        perf = item.get("inference_perf", {})
        if not isinstance(perf, dict):
            raise ConfigError(f"tests.{name}.inference_perf must be a mapping")
        tests[name] = TestConfig(
            _boolean(item.get("enabled", True), f"tests.{name}.enabled"), perf
        )
    output_raw = _mapping(raw.get("output", {}), "output")
    _keys(output_raw, {"directory", "format", "keep_raw"}, "output")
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
            raise ConfigError(f"invalid YAML in {source}: {exc}") from exc
        raw = _mapping({} if loaded is None else loaded, "config")
    if overrides:
        raw = merge_config(raw, overrides)
    return _parse(_expand(raw))


def render_config(config: MoziaConfig, timestamp: str | None = None) -> dict[str, Any]:
    data = config.to_dict()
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
