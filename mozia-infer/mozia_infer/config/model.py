from dataclasses import dataclass, field
from typing import Any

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
    tests: dict[str, TestConfig] = field(default_factory=lambda: {name: TestConfig() for name in TEST_TYPES})
    output: OutputConfig = field(default_factory=OutputConfig)

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "project": self.project,
                "target": self.target.__dict__,
                "execution": {**self.execution.__dict__, "extra_args": list(self.execution.extra_args)},
                "tests": {name: {"enabled": item.enabled, "inference_perf": item.inference_perf} for name, item in self.tests.items()},
                "output": self.output.__dict__}
