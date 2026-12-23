"""Compatibility imports for the previous executor layout."""

from ..acceptance import execute
from ..client import Client
from ..results import AcceptanceCheck, AcceptanceReport

__all__ = ["AcceptanceCheck", "AcceptanceReport", "Client", "execute"]
