import sys
import tempfile
import unittest
from pathlib import Path
from mozia_infer.executor import run_test

class ExecutorTests(unittest.TestCase):
    def test_executes_command_and_saves_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(f"target:\n  base_url: http://127.0.0.1:8000\noutput:\n  directory: {tmp}/results/{{timestamp}}\nexecution:\n  inference_perf_command: {sys.executable}\n  extra_args: [-c, print(123)]\n", encoding="utf-8")
            result = run_test(path, "accept", timestamp="fixed")
            self.assertEqual(result.status, "passed")
            self.assertTrue(Path(result.stdout_file).is_file())
            self.assertTrue((Path(result.output_directory) / "run-summary.json").is_file())

    def test_timeout_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(f"output:\n  directory: {tmp}/results/{{timestamp}}\nexecution:\n  inference_perf_command: {sys.executable}\n  extra_args: [-c, 'import time; time.sleep(2)']\n  timeout_seconds: 1\n", encoding="utf-8")
            result = run_test(path, "accept", timestamp="fixed")
            self.assertEqual(result.status, "timeout")

if __name__ == "__main__":
    unittest.main()
