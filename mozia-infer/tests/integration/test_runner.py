import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from mozia_infer.config import ConfigError
from mozia_infer.runner import run_test, run_tests


class RunnerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.yaml"
        engine = Path(__file__).resolve().parents[1] / "fixtures" / "fake_engine.py"
        self.command = f'"{Path(sys.executable).as_posix()}" "{engine.as_posix()}"'

    def configure(self, **options):
        config = {
            "execution": {"inference_perf_command": self.command, **options},
            "tests": {
                "accept": {"enabled": False},
                "matrix": {"inference_perf": {"api": {"streaming": False}}},
            },
        }
        self.path.write_text(yaml.safe_dump(config), encoding="utf-8")

    def test_batch_uses_shared_directory_and_engine_args(self):
        self.configure()
        first, second = run_tests(self.path, ["matrix", "capacity"])
        self.assertEqual(
            [first.status, second.status],
            ["passed", "passed"],
            [first.error, second.error],
        )
        folder = Path(first.output_directory)
        self.assertEqual(folder.parent, Path(second.output_directory).parent)
        self.assertIn("mock engine", Path(first.stdout_file).read_text())
        self.assertIn("diagnostic", Path(first.stderr_file).read_text())
        self.assertEqual(
            json.loads((folder / "run-summary.json").read_text(encoding="utf-8")),
            first.to_dict(),
        )
        self.assertFalse(
            yaml.safe_load(
                (folder / "inference-perf.yaml").read_text(encoding="utf-8")
            )["api"]["streaming"]
        )

    def test_invalid_selection_precedes_execution(self):
        self.configure()
        with self.assertRaises(ConfigError):
            run_tests(self.path, ["matrix", "accept"])
        self.assertFalse((self.path.parent / "results").exists())

    def test_timeout_is_reported(self):
        self.configure(extra_args=["--delay", "5"], timeout_seconds=1)
        self.assertEqual(run_test(self.path, "soak").status, "timeout")

    def test_missing_summary_cannot_reuse_previous_result(self):
        self.configure()
        first = run_test(self.path, "matrix", timestamp="fixed")
        self.configure(env={"MOZIA_TEST_MODE": "skip"})
        second = run_test(self.path, "matrix", timestamp="fixed")
        self.assertEqual(first.status, "passed")
        self.assertEqual(second.return_code, 0)
        self.assertEqual(second.status, "failed")
        self.assertNotEqual(first.output_directory, second.output_directory)
