"""Compatibility import for collectors.prometheus."""
import sys
from importlib import import_module

sys.modules[__name__] = import_module("mozia_infer.collectors.prometheus")
