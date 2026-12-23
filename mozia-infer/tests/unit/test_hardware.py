import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from mozia_infer.config import ExecutionConfig, load_config
from mozia_infer.environment import _resources
from mozia_infer.hardware import detect_hardware


class HardwareTests(unittest.TestCase):
    @patch("mozia_infer.hardware._output")
    def test_auto_falls_back_to_ppu_with_selected_interpreter(self, output):
        output.side_effect = [
            FileNotFoundError,
            FileNotFoundError,
            "driver startup\n" + json.dumps([False, [["PPU-ZW805", 96 * 2**30]] * 8]),
        ]
        cfg = load_config(
            overrides={
                "execution": {
                    "hardware_python": "./runtime/python",
                    "require_gpu": True,
                    "min_device_count": 8,
                    "min_device_memory_gib": 96,
                }
            }
        )
        checks = {c.name: c for c in _resources(cfg, Path.cwd())}
        self.assertIn("PPU-ZW805", checks["gpu"].message)
        self.assertEqual(checks["total-memory"].message, "768 GiB")
        self.assertTrue(all(c.status == "pass" for c in checks.values()))
        self.assertEqual(
            output.call_args.args[0][0], str(Path.cwd() / "runtime/python")
        )

    @patch("mozia_infer.hardware._output")
    def test_minimum_applies_to_every_card(self, output):
        output.return_value = json.dumps(
            [
                False,
                [
                    ["PPU-ZW805", 96 * 2**30],
                    ["PPU-ZW805", 48 * 2**30],
                    ["NVIDIA A100", 80 * 2**30],
                ],
            ]
        )
        cfg = load_config(
            overrides={
                "execution": {
                    "accelerator_type": "ppu",
                    "min_device_count": 3,
                    "min_device_memory_gib": 64,
                }
            }
        )
        failures = {c.name for c in _resources(cfg, Path.cwd()) if c.status == "fail"}
        self.assertEqual(failures, {"device-count", "device-memory"})

    @patch(
        "mozia_infer.hardware._output",
        side_effect=subprocess.TimeoutExpired("probe", 30),
    )
    def test_unavailable_optional_vs_required(self, output):
        for opts, status in [
            ({}, "warning"),
            ({"require_gpu": True}, "fail"),
            ({"accelerator_type": "ppu"}, "fail"),
            ({"min_device_count": 1}, "fail"),
        ]:
            cfg = load_config(overrides={"execution": opts})
            check = next(c for c in _resources(cfg, Path.cwd()) if c.name == "gpu")
            self.assertEqual(check.status, status)

    @patch("mozia_infer.hardware._output")
    def test_native_memory_units(self, output):
        output.side_effect = [
            "NVIDIA A100, 81920, 550.0",
            "CUDA Version: 12.1",
            json.dumps(
                {"card0": {"Card series": "AMD", "VRAM Total Memory (B)": 64 * 2**30}}
            ),
        ]
        nvidia = detect_hardware(ExecutionConfig(), Path.cwd())
        amd = detect_hardware(ExecutionConfig(accelerator_type="amd"), Path.cwd())
        self.assertEqual(nvidia.devices[0].memory_gib, 80)
        self.assertEqual(nvidia.cuda, "CUDA Version: 12.1")
        self.assertEqual(amd.devices[0].memory_gib, 64)
