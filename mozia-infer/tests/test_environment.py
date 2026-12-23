import tempfile
import unittest
from pathlib import Path

from mozia_infer.environment import run_environment_check


class EnvironmentTests(unittest.TestCase):
    def test_valid_checkout_is_ok_without_target_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text("target:\n  base_url: http://127.0.0.1:1\n", encoding="utf-8")
            report = run_environment_check(path, probe_target=False)
            self.assertFalse(report.failed)
            self.assertEqual({check.status for check in report.checks if check.required}, {"pass"})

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
            self.assertTrue(any(check.name == "config" and check.status == "fail" for check in report.checks))


if __name__ == "__main__":
    unittest.main()
