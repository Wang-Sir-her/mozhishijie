import os
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import yaml

from .model import TEST_TYPES, ExecutionConfig, MoziaConfig, OutputConfig, TargetConfig, TestConfig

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
    if isinstance(value, list): return [_expand(item) for item in value]
    if isinstance(value, dict): return {key: _expand(item) for key, item in value.items()}
    return value

def _merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        result[key] = _merge(result[key], value) if isinstance(value, Mapping) and isinstance(result.get(key), dict) else deepcopy(value)
    return result

def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict): raise ConfigError(f"{path} must be a mapping")
    return value

def _keys(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown: raise ConfigError(f"{path} contains unknown key(s): {', '.join(unknown)}")

def _string(value: Any, path: str, required: bool = False) -> str | None:
    if value is None and not required: return None
    if not isinstance(value, str) or (required and not value.strip()): raise ConfigError(f"{path} must be a non-empty string")
    return value

def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool): raise ConfigError(f"{path} must be a boolean")
    return value

def _integer(value: Any, path: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum: raise ConfigError(f"{path} must be an integer >= {minimum}")
    return value

def _parse(raw: dict[str, Any]) -> MoziaConfig:
    _keys(raw, {"version", "project", "target", "execution", "tests", "output"}, "config")
    version = _integer(raw.get("version", 1), "version", 1)
    if version != 1: raise ConfigError("version must be 1")
    project = _string(raw.get("project", "mozia-infer"), "project", True)
    target_raw = _mapping(raw.get("target", {}), "target")
    _keys(target_raw, {"base_url", "model", "api_type", "server_type", "tokenizer", "verify_tls"}, "target")
    target = TargetConfig(base_url=_string(target_raw.get("base_url", TargetConfig.base_url), "target.base_url", True), model=_string(target_raw.get("model", ""), "target.model") or "", api_type=_string(target_raw.get("api_type", "chat"), "target.api_type", True), server_type=_string(target_raw.get("server_type", "vllm"), "target.server_type", True), tokenizer=_string(target_raw.get("tokenizer"), "target.tokenizer"), verify_tls=_boolean(target_raw.get("verify_tls", True), "target.verify_tls"))
    if not target.base_url.startswith(("http://", "https://")): raise ConfigError("target.base_url must start with http:// or https://")
    execution_raw = _mapping(raw.get("execution", {}), "execution")
    _keys(execution_raw, {"inference_perf_command", "timeout_seconds", "extra_args", "env"}, "execution")
    args, env = execution_raw.get("extra_args", []), _mapping(execution_raw.get("env", {}), "execution.env")
    if not isinstance(args, list) or any(not isinstance(item, str) for item in args): raise ConfigError("execution.extra_args must be a list of strings")
    if any(not isinstance(key, str) or not isinstance(value, str) for key, value in env.items()): raise ConfigError("execution.env must map strings to strings")
    execution = ExecutionConfig(_string(execution_raw.get("inference_perf_command", "inference-perf"), "execution.inference_perf_command", True), _integer(execution_raw.get("timeout_seconds", 3600), "execution.timeout_seconds", 1), tuple(args), dict(env))
    tests_raw = _mapping(raw.get("tests", {}), "tests")
    unknown = sorted(set(tests_raw) - set(TEST_TYPES))
    if unknown: raise ConfigError(f"tests contains unknown test type(s): {', '.join(unknown)}")
    tests = {}
    for name in TEST_TYPES:
        item = _mapping(tests_raw.get(name, {}), f"tests.{name}")
        _keys(item, {"enabled", "inference_perf"}, f"tests.{name}")
        perf = item.get("inference_perf", {})
        if not isinstance(perf, dict): raise ConfigError(f"tests.{name}.inference_perf must be a mapping")
        tests[name] = TestConfig(_boolean(item.get("enabled", True), f"tests.{name}.enabled"), perf)
    output_raw = _mapping(raw.get("output", {}), "output")
    _keys(output_raw, {"directory", "format", "keep_raw"}, "output")
    output_format = _string(output_raw.get("format", "json"), "output.format", True)
    if output_format not in {"json", "yaml"}: raise ConfigError("output.format must be json or yaml")
    output = OutputConfig(_string(output_raw.get("directory", "./results/{timestamp}"), "output.directory", True), output_format, _boolean(output_raw.get("keep_raw", True), "output.keep_raw"))
    return MoziaConfig(version, project, target, execution, tests, output)

def load_config(path: str | Path | None = None, overrides: Mapping[str, Any] | None = None) -> MoziaConfig:
    raw = {}
    if path is not None:
        source = Path(path)
        if not source.is_file(): raise ConfigError(f"configuration file does not exist: {source}")
        raw = _mapping(yaml.safe_load(source.read_text(encoding="utf-8")) or {}, "config")
    raw = _expand(raw)
    if overrides: raw = _expand(_merge(raw, overrides))
    return _parse(raw)

def render_config(config: MoziaConfig, timestamp: str | None = None) -> dict[str, Any]:
    data = config.to_dict(); stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    data["output"]["directory"] = data["output"]["directory"].replace("{timestamp}", stamp)
    return data

def write_example_config(path: str | Path) -> None:
    example = {"version": 1, "project": "mozia-infer", "target": {"base_url": "http://127.0.0.1:8000", "model": "Qwen/Qwen3-8B", "api_type": "chat", "server_type": "vllm", "verify_tls": True}, "execution": {"inference_perf_command": "inference-perf", "timeout_seconds": 3600, "extra_args": [], "env": {}}, "tests": {name: {"enabled": name == "accept", "inference_perf": {}} for name in TEST_TYPES}, "output": {"directory": "./results/{timestamp}", "format": "json", "keep_raw": True}}
    destination = Path(path); destination.parent.mkdir(parents=True, exist_ok=True); destination.write_text(yaml.safe_dump(example, allow_unicode=True, sort_keys=False), encoding="utf-8")
