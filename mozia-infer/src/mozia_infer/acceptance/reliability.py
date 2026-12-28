"""Compatibility import for executors.acceptance.reliability."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.executors.acceptance.reliability")
