"""Compatibility import for infrastructure.http."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.infrastructure.http")
