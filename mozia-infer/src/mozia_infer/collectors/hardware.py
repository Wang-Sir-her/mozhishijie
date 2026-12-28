"""Discover local accelerators. Vendor PyTorch builds stay in their own interpreter."""

import csv
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..core.models import ExecutionConfig


@dataclass(frozen=True)
class Device:
    name: str
    memory_gib: float
    driver: str = ""


@dataclass(frozen=True)
class Inventory:
    source: str
    devices: tuple[Device, ...]
    cuda: str = ""


def _output(command, timeout=5):
    return subprocess.run(
        command,
        capture_output=True,
        check=True,
        text=True,
        errors="replace",
        timeout=timeout,
    ).stdout.strip()


def _nvidia():
    output = _output(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    devices = tuple(
        Device(name, int(memory) / 1024, driver)
        for name, memory, driver in csv.reader(
            output.splitlines(), skipinitialspace=True
        )
    )
    cuda = ""
    if devices:
        try:
            cuda = next(
                (
                    line.strip()
                    for line in _output(["nvidia-smi"]).splitlines()
                    if "CUDA Version" in line
                ),
                "",
            )
        except (OSError, subprocess.SubprocessError):
            pass  # The optional banner can fail even when the device query succeeded.
    return Inventory("nvidia-smi", devices, cuda)


def _amd():
    output = _output(
        [
            "rocm-smi",
            "--showproductname",
            "--showmeminfo",
            "vram",
            "--showdriverversion",
            "--json",
        ]
    )
    data = json.loads(output)
    driver = data.get("system", {}).get("Driver version", "")
    devices = []
    for key, card in data.items():
        if key.startswith("card"):
            name = card.get("Card series") or card.get("Card model") or key
            devices.append(
                Device(name, int(card["VRAM Total Memory (B)"]) / 2**30, driver)
            )
    return Inventory("rocm-smi", tuple(devices))


_TORCH_PROBE = """
import json, torch
cards = []
if torch.cuda.is_available():
    for i in range(torch.cuda.device_count()):
        cards.append([torch.cuda.get_device_name(i), torch.cuda.get_device_properties(i).total_memory])
print(json.dumps([bool(getattr(torch.version, 'hip', None)), cards]))
"""


def _torch(python: str, kind: str):
    output = _output([python, "-I", "-c", _TORCH_PROBE], timeout=30)
    hip, cards = json.loads(output.splitlines()[-1])
    devices = []
    for name, memory in cards:
        upper = name.upper()
        if "PPU" in upper:
            vendor = "ppu"
        elif hip or "AMD" in upper:
            vendor = "amd"
        elif "NVIDIA" in upper or "TESLA" in upper:
            vendor = "nvidia"
        else:
            vendor = "unknown"
        if kind in ("auto", vendor):
            devices.append(Device(name, int(memory) / 2**30))
    return Inventory("PyTorch", tuple(devices))


def detect_hardware(options: ExecutionConfig, cwd: Path) -> Inventory:
    kind = options.accelerator_type
    python = options.hardware_python or sys.executable
    if os.path.dirname(python):
        python = str(cwd / python)
    failures = []
    for vendor, probe in (
        ("nvidia", _nvidia),
        ("amd", _amd),
        ("torch", lambda: _torch(python, kind)),
    ):
        if vendor != "torch" and kind not in ("auto", vendor):
            continue
        try:
            inventory = probe()
            if inventory.devices and all(
                card.memory_gib > 0 for card in inventory.devices
            ):
                return inventory
            failures.append(f"{vendor}: no matching devices")
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            LookupError,
            TypeError,
            AttributeError,
            OverflowError,
            csv.Error,
        ) as exc:
            failures.append(f"{vendor}: {type(exc).__name__}")
    raise RuntimeError(f"No {kind} accelerator found ({', '.join(failures)})")
