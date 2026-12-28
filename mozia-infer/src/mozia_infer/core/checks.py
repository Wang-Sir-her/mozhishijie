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


def positive(value, path, require_integer=False):
    if require_integer:
        return integer(value, path, 1)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ConfigError(f"{path} must be a positive number")
    return value


def fraction(value, key):
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise ConfigError(f"{key} must be a fraction in [0,1]")
