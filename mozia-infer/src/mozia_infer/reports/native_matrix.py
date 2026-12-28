"""Compatibility import for analysis.native_matrix."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.analysis.native_matrix")
