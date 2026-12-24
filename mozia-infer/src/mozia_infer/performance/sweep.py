"""Compatibility import for workloads.sweep."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.workloads.sweep")
