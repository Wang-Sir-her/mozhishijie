"""Static registrations shared by config validation and execution."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .acceptance import basic, context, multimodal, probes, reliability, thinking, tools
from .client import Client
from .config import ConfigError, TargetConfig
from .config.validate import integer, keys
from .performance.capacity import Capacity
from .performance.common import Strategy
from .performance.matrix import Matrix
from .performance.replay import Replay
from .performance.soak import Soak
from .performance.stress import Stress

PERFORMANCE_TESTS: dict[str, Strategy] = {
    "matrix": Matrix(),
    "capacity": Capacity(),
    "stress": Stress(),
    "soak": Soak(),
    "replay": Replay(),
}


def test_types() -> tuple[str, ...]:
    return ("accept", *PERFORMANCE_TESTS)


@dataclass(frozen=True)
class Check:
    run: Callable[[Client, dict, Path], dict | None]
    validate: Callable[[dict, TargetConfig], None] | None = None
    options: tuple[str, ...] = ()


BASIC_CHECKS = {
    "model-list": basic.models,
    "chat-completion": basic.chat,
    "chat-stream": basic.stream,
}
OPTIONAL_CHECKS = {
    "openai-error": Check(probes.missing_messages),
    "dialog": Check(probes.dialog),
    "history": Check(probes.history),
    "unicode": Check(probes.unicode_echo),
    "schema": Check(probes.schema),
    "limit": Check(probes.limit),
    "single-tool": Check(probes.single_tool),
    "select-tool": Check(probes.select_tool),
    "parallel-tool": Check(probes.parallel_tool),
    "tool-return": Check(probes.tool_return),
    "tools": Check(tools.tools),
    "structured": Check(tools.structured),
    "multimodal": Check(
        multimodal.check, multimodal.validate, ("media", "expected_text")
    ),
    "thinking": Check(thinking.check, thinking.validate, ("thinking_parameter",)),
    "repetition": Check(reliability.repetition),
    "context": Check(context.check, context.validate),
    "isolation": Check(
        reliability.isolation, reliability.validate_isolation, ("parallel",)
    ),
    "recovery": Check(reliability.recovery),
}


def acceptance_options() -> set[str]:
    allowed = {"checks", "max_tokens"}
    for spec in OPTIONAL_CHECKS.values():
        allowed.update(spec.options)
    return allowed


def validate_acceptance(options, perf, target):
    keys(options, acceptance_options(), "tests.accept.options")
    if perf:
        raise ConfigError(
            "accept uses options.checks instead of inference_perf settings"
        )
    checks = options.get("checks", [])
    if (
        not isinstance(checks, list)
        or any(not isinstance(x, str) or x not in OPTIONAL_CHECKS for x in checks)
        or len(set(checks)) != len(checks)
    ):
        raise ConfigError("accept.checks requires distinct supported names")
    integer(options.get("max_tokens", 256), "max_tokens", 1)
    for name, spec in OPTIONAL_CHECKS.items():
        if spec.validate and (
            name in checks or set(spec.options).intersection(options)
        ):
            spec.validate(options, target)
