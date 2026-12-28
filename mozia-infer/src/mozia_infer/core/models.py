"""Configuration data shared by the loader, checks and performance strategies."""

from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import ConfigError

BUILTINS = ("accept", "matrix", "capacity", "stress", "soak", "replay", "accuracy")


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
    evalscope_command: str = 'evalscope'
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


def default_tests() -> dict[str, TestConfig]:
    return {name: TestConfig(enabled=name == "accept") for name in BUILTINS}


@dataclass(frozen=True)
class MoziaConfig:
    version: int = 1
    project: str = "mozia-infer"
    target: TargetConfig = field(default_factory=TargetConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    tests: dict[str, TestConfig] = field(default_factory=default_tests)
    output: OutputConfig = field(default_factory=OutputConfig)
    monitoring: dict = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["execution"]["extra_args"] = list(self.execution.extra_args)
        return data
