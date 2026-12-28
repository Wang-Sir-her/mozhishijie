"""Public configuration API."""

from .loader import (
    SECRET,
    load_config,
    merge_config,
    redact,
    render_config,
    write_example_config,
)
from .models import (
    ConfigError,
    ExecutionConfig,
    MoziaConfig,
    OutputConfig,
    TargetConfig,
    TestConfig,
)
from .validate import APIS, SERVERS, validate_options

__all__ = [
    "APIS",
    "SECRET",
    "SERVERS",
    "ConfigError",
    "ExecutionConfig",
    "MoziaConfig",
    "OutputConfig",
    "TargetConfig",
    "TestConfig",
    "load_config",
    "merge_config",
    "redact",
    "render_config",
    "validate_options",
    "write_example_config",
]


def __getattr__(name: str):
    """Resolve legacy config constants after the registry has loaded."""
    if name not in {"TEST_TYPES", "CHECKS", "OPTIONS"}:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from .. import registry

    if name == "TEST_TYPES":
        return registry.test_types()
    if name == "CHECKS":
        return set(registry.OPTIONAL_CHECKS)
    return {
        "accept": registry.acceptance_options(),
        'accuracy': set(registry.ACCURACY.options),
        **{key: set(task.options) for key, task in registry.PERFORMANCE_TESTS.items()},
    }
