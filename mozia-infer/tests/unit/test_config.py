import os
import tempfile
import unittest
from pathlib import Path

from mozia_infer.config import (
    ConfigError,
    load_config,
    render_config,
    write_example_config,
)


class ConfigTests(unittest.TestCase):
    def test_example_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            write_example_config(path)
            config = load_config(path)
            self.assertEqual(config.project, "mozia-infer")
            self.assertEqual(
                render_config(config, "20261222-010203")["output"]["directory"],
                "./results/20261222-010203",
            )

    def test_inconsistent_workloads_are_rejected(self):
        for name, options in [
            ("matrix", {"concurrency": [2], "requests": 1}),
            ("capacity", {"rates": [2], "concurrency": [1]}),
            ("stress", {"rates": [1, 6], "max_rate": 5}),
            ("replay", {"file": "x.csv", "speed": 2, "interval_ms": 50}),
            ("accept", {"checks": ["context"]}),
        ]:
            with self.subTest(name=name), self.assertRaises(ConfigError):
                load_config(overrides={"tests": {name: {"options": options}}})

    def test_device_constraints_and_thinking_flag(self):
        for key, value in [
            ("min_device_count", 0),
            ("min_device_count", True),
            ("min_device_memory_gib", -1),
            ("min_device_memory_gib", float("nan")),
            ("accelerator_type", "other"),
            ("hardware_python", " "),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(ConfigError):
                load_config(overrides={"execution": {key: value}})
        with self.assertRaises(ConfigError):
            load_config(
                overrides={
                    "tests": {
                        "accept": {"options": {"thinking_parameter": "unexpected"}}
                    }
                }
            )

    def test_concurrent_workload_requires_worker(self):
        with self.assertRaises(ConfigError):
            load_config(
                overrides={
                    "tests": {
                        "matrix": {"inference_perf": {"load": {"num_workers": 0}}}
                    }
                }
            )

    def test_unknown_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "target:\n  base_url: http://localhost:8000\n  typo: true\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "unknown key"):
                load_config(path)

    def test_environment_variable(self):
        os.environ["MOZIA_URL_TEST"] = "https://example.test"
        try:
            config = load_config(
                overrides={"target": {"base_url": "$" + "{MOZIA_URL_TEST}"}}
            )
            self.assertEqual(config.target.base_url, "https://example.test")
        finally:
            os.environ.pop("MOZIA_URL_TEST", None)


if __name__ == "__main__":
    unittest.main()
