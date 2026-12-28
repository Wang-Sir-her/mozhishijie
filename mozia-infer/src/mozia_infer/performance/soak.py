"""Compatibility import for workloads.soak."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.workloads.soak")
