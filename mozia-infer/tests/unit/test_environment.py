import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mozia_infer.environment import run_environment_check


class EnvironmentTests(unittest.TestCase):
    @patch(
        "mozia_infer.environment.subprocess.run",
        side_effect=[
            FileNotFoundError,
            FileNotFoundError,
            FileNotFoundError,
            subprocess.CompletedProcess([], 0, b"--config_file", b""),
        ],
    )
    @patch("mozia_infer.executors.performance.shutil.which", return_value="engine")
    def test_engine_available_without_target_probe(self, which, run):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "target:\n  base_url: http://127.0.0.1:1\ntests: {matrix: {}}\n",
                encoding="utf-8",
            )
            report = run_environment_check(path, probe_target=False)
            which.assert_called_once()
            self.assertFalse(report.failed)
            self.assertEqual(
                {check.status for check in report.checks if check.required}, {"pass"}
            )

    @patch("mozia_infer.executors.performance.shutil.which", return_value=None)
    def test_source_checkout_does_not_replace_executable(self, which):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text("tests: {matrix: {}}", encoding="utf-8")
            report = run_environment_check(path, probe_target=False)
            self.assertTrue(report.failed)
            self.assertTrue(
                any(
                    c.name == "inference-perf" and c.status == "fail"
                    for c in report.checks
                )
            )

    def test_missing_config_fails(self):
        report = run_environment_check(Path("does-not-exist.yaml"), probe_target=False)
        self.assertTrue(report.failed)
        self.assertIn("config-file", {check.name for check in report.checks})

    def test_invalid_config_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text("target:\n  typo: true\n", encoding="utf-8")
            report = run_environment_check(path, probe_target=False)
            self.assertTrue(report.failed)
            self.assertTrue(
                any(
                    check.name == "config" and check.status == "fail"
                    for check in report.checks
                )
            )


if __name__ == "__main__":
    unittest.main()
