"""Small boundary shared by the registry and the batch runner."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .models import MoziaConfig


@dataclass(frozen=True)
class Context:
    config: MoziaConfig
    name: str
    directory: Path
    cwd: Path


class Executor(Protocol):
    def __call__(self, context: Context) -> dict: ...


@dataclass(frozen=True)
class Task:
    execute: Executor
    engine: str
    blocking: bool = False
    prerequisite: bool = False
