import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.project = Path(__file__).resolve().parents[2]

    def cli(self, *args, expected=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "mozia_infer.cli", *args],
            cwd=self.folder,
            env={
                **os.environ,
                "PYTHONPATH": str(self.project / "src"),
                "PYTHONUTF8": "1",
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return proc

    def test_init_show_and_invalid_task(self):
        self.cli("config", "init")
        data = json.loads(self.cli("config", "show", "--format", "json").stdout)
        self.assertEqual(
            [k for k, v in data["tests"].items() if v["enabled"]], ["accept"]
        )
        proc = self.cli("run", "mozia-infer.yaml", "stress", expected=2)
        self.assertEqual(proc.stdout, "")
        self.assertIn("disabled", proc.stderr)

    def test_engine_failure_is_json_and_archive_can_be_verified(self):
        fake = self.project / "tests/fixtures/fake_engine.py"
        command = f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"'
        data = {
            "target": {"server_type": "mock"},
            "execution": {
                "inference_perf_command": command,
                "env": {"MOZIA_TEST_MODE": "corrupt"},
            },
            "tests": {"matrix": {}},
        }
        (self.folder / "batch.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
        [row] = json.loads(
            self.cli("run", "batch.yaml", "--format", "json", expected=1).stdout
        )
        self.assertEqual((row["status"], row["category"]), ("failed", "validation"))
        archive = Path(row["output_directory"]).parent.with_suffix(".zip")
        self.cli("verify", str(archive))
