import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import yaml

from mozia_infer.config import ConfigError, load_config
from mozia_infer.performance.common import Strategy, constant
from mozia_infer.registry import PERFORMANCE_TESTS
from mozia_infer.results import ErrorType, failure
from mozia_infer.runner import run_test, run_tests
from mozia_infer.validation import verify_archive


class RunnerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.yaml"
        engine = Path(__file__).resolve().parents[1] / "fixtures" / "fake_engine.py"
        self.command = f'"{Path(sys.executable).as_posix()}" "{engine.as_posix()}"'

    def configure(self, **options):
        config = {
            "target": {"server_type": "mock"},
            "execution": {
                "inference_perf_command": self.command,
                "probe_target": False,
                **options,
            },
            "tests": {
                "accept": {"enabled": False},
                "capacity": {"options": {"rates": [1], "seconds": 1}},
                "soak": {},
                "matrix": {"inference_perf": {"api": {"streaming": False}}},
            },
        }
        self.path.write_text(yaml.safe_dump(config), encoding="utf-8")

    def update(self, **sections):
        config = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        config.update(sections)
        self.path.write_text(yaml.safe_dump(config), encoding="utf-8")

    def test_new_strategy_needs_only_a_registry_entry(self):
        class Probe(Strategy):
            options = frozenset({"duration"})
            block_on_failure = True

            def validate(self, options, perf, target, enabled):
                if enabled and options.get("duration") != 2:
                    raise ConfigError("expected two seconds")

            def build_plans(self, config, options, cwd, root):
                yield {"probe": True}, {"load": constant(1, options["duration"])}

            def evaluate(self, config, options, summary, failed):
                return failed or failure(ErrorType.VALIDATION, "指标不一致")

        self.configure()
        with patch.dict(PERFORMANCE_TESTS, {"probe": Probe()}):
            self.update(tests={"probe": {}})
            with self.assertRaisesRegex(ConfigError, "two seconds"):
                load_config(self.path)
            self.update(tests={"probe": {"options": {"duration": 2}}, "matrix": {}})
            probe, blocked = run_tests(self.path, ["probe", "matrix"])
        self.assertEqual(
            (probe.status, probe.category, probe.return_code),
            ("failed", "validation", 0),
        )
        self.assertEqual((blocked.status, blocked.category), ("skipped", "probe"))
        settings = yaml.safe_load(
            (Path(probe.output_directory) / "inference-perf.yaml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(settings["load"]["stages"][0]["duration"], 2)

    def test_matrix_product_yaml_archive_and_secret(self):
        self.configure()
        key = "test-model-key-253"
        self.update(
            tests={
                "matrix": {"options": {"input_tokens": [16, 32], "concurrency": [1, 2]}}
            },
            target={"server_type": "mock", "api_key": key},
            output={"format": "yaml", "keep_raw": False},
        )
        result = run_test(self.path, "matrix")
        self.assertEqual(result.status, "passed", result.error)
        folder = Path(result.output_directory)
        summary = json.loads(
            (folder / "performance-summary.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(summary["cases"]), 4)
        report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(report['totals']['points'], 4)
        self.assertTrue((folder / 'report.html').is_file())
        self.assertFalse(list(folder.rglob('*per_request_lifecycle_metrics.json')))
        self.assertTrue((folder.parent / "run.yaml").is_file())
        archive = folder.parent.with_suffix(".zip")
        self.assertTrue(verify_archive(archive)[0])
        self.assertTrue(archive.with_suffix(".verification.json").exists())
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                self.assertNotIn(key.encode(), z.read(name), name)
                self.assertNotIn("per_request", name)

    def test_matrix_native_raw_is_separate_and_rebuildable(self):
        from mozia_infer.reports.bundle import generate

        self.configure(env={'MOZIA_TEST_MODE': 'computed'})
        result = run_test(self.path, 'matrix')
        self.assertEqual(result.status, 'passed', result.error)
        folder = Path(result.output_directory)
        raw = folder / 'raw'
        self.assertTrue((raw / 'case-0001' / 'per_request_lifecycle_metrics.json').exists())
        report = json.loads((folder / 'report.json').read_text(encoding='utf-8'))
        self.assertEqual(report['points'][0]['metrics']['decode'], 50)
        self.assertEqual(report['points'][0]['metrics']['TTFT'], 140)
        self.assertEqual(report['points'][0]['metrics']['ITL'], 22)
        self.assertNotIn('prefill', report['points'][0]['metrics'])
        rebuilt = self.path.parent / 'rebuilt.json'
        generate(raw, rebuilt)
        self.assertEqual(rebuilt.read_bytes(), (folder / 'report.json').read_bytes())

    def test_stress_stops_and_capacity_reports_best_level(self):
        self.configure(env={"MOZIA_TEST_MODE": "failure"})
        tests = {
            name: {"options": {"rates": [1, 2, 3], "seconds": 1}}
            for name in ("capacity", "stress")
        }
        self.update(tests=tests)
        capacity, stress = run_tests(self.path)
        self.assertEqual([capacity.status, stress.status], ["passed", "failed"])

        def summary(item):
            return json.loads(
                (Path(item.output_directory) / "performance-summary.json").read_text(
                    encoding="utf-8"
                )
            )

        self.assertEqual(summary(capacity)["max_qualified"], {"rate": 1})
        self.assertEqual(len(summary(stress)["cases"]), 2)
        self.assertEqual(stress.category, "threshold")

    def test_windowed_soak_and_retimed_trace(self):
        self.configure()
        trace = self.path.parent / "input.csv"
        trace.write_text(
            "2026-01-01T00:00:00Z,8,4\n2026-01-01T00:00:01Z,8,4\n", encoding="utf-8"
        )
        self.update(
            tests={
                "soak": {"options": {"seconds": 3, "window_seconds": 2}},
                "replay": {"options": {"file": trace.name, "speed": 2}},
            }
        )
        soak, replay = run_tests(self.path)
        self.assertEqual([soak.status, replay.status], ["passed", "passed"])
        self.assertTrue(
            (Path(soak.output_directory) / "case-0002" / "case-result.json").exists()
        )
        self.assertIn(
            "00:00:00.500000",
            (Path(replay.output_directory) / "trace.csv").read_text(encoding="utf-8"),
        )
        trace.write_text("invalid,0,4", encoding="utf-8")
        self.assertEqual(run_test(self.path, "replay").status, "failed")

    def test_invalid_stage_is_a_validation_failure(self):
        self.configure(env={"MOZIA_TEST_MODE": "corrupt"})
        self.assertEqual(run_test(self.path, "matrix").category, "validation")

    @patch("mozia_infer.runner.performance.execute")
    @patch("urllib.request.urlopen", side_effect=ConnectionRefusedError)
    def test_acceptance_failure_blocks_selected_performance(self, request, execute):
        self.configure()
        self.update(tests={"accept": {}, "matrix": {}}, target={"model": "demo"})
        results = run_tests(self.path, ["matrix"])
        self.assertEqual([r.status for r in results], ["failed", "skipped"])
        execute.assert_not_called()

    @patch("mozia_infer.runner.preflight", side_effect=KeyboardInterrupt)
    def test_interrupt_writes_cancelled_batch(self, preflight):
        self.configure()
        result = run_test(self.path, "matrix")
        self.assertEqual(result.status, "cancelled")
        self.assertTrue((Path(result.output_directory) / "run.json").exists())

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
