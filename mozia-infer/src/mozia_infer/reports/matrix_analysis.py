"""Compatibility import for analysis.matrix_analysis."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.analysis.matrix_analysis")
