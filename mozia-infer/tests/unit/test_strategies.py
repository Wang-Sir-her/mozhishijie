import unittest
from pathlib import Path
from unittest.mock import patch

from mozia_infer.config import ConfigError, MoziaConfig, load_config
from mozia_infer.performance import engine
from mozia_infer.registry import PERFORMANCE_TESTS
from mozia_infer.results import ErrorType, failure


class StrategyTests(unittest.TestCase):
    def test_legacy_config_imports_follow_registry(self):
        from mozia_infer.config import APIS, CHECKS, OPTIONS, SERVERS, TEST_TYPES

        self.assertIn("chat", APIS)
        self.assertIn("mock", SERVERS)
        self.assertEqual(TEST_TYPES, tuple(MoziaConfig().tests))
        self.assertIn("structured", CHECKS)
        self.assertIn("thinking_parameter", OPTIONS["accept"])
        self.assertEqual(OPTIONS["stress"], PERFORMANCE_TESTS["stress"].options)

    def test_registry_drives_defaults_and_rejects_unrelated_options(self):
        self.assertEqual(list(MoziaConfig().tests), ["accept", *PERFORMANCE_TESTS, 'accuracy'])
        for name in PERFORMANCE_TESTS:
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ConfigError, "unknown key"),
            ):
                load_config(
                    overrides={"tests": {name: {"options": {"unknown_option": 1}}}}
                )

    def test_native_stages_still_receive_goodput_settings(self):
        native = {"load": {"type": "constant", "stages": [{"rate": 2, "duration": 4}]}}
        cfg = load_config(overrides={"tests": {"capacity": {"inference_perf": native}}})
        [(parameters, plan)] = engine.plans(cfg, "capacity", Path.cwd(), Path.cwd())
        self.assertTrue(parameters["native"])
        settings = engine.build_config(cfg, "capacity", Path.cwd(), plan)
        self.assertEqual(settings["load"]["stages"], native["load"]["stages"])
        self.assertEqual(
            settings["report"]["goodput"]["constraints"], {"ttft": 2.0, "tpot": 0.1}
        )

    def test_strategy_validators_keep_workload_limits(self):
        for name, opts in [
            ("matrix", {"input_tokens": [1, 1]}),
            ("capacity", {"slo": {"ttft": 0}}),
            ("stress", {"rates": [1, 5]}),
            ("soak", {"seconds": 11, "window_seconds": 5, "rate": 0.2}),
            ("replay", {"speed": 0, "file": "x.csv"}),
        ]:
            with self.subTest(name=name), self.assertRaises(ConfigError):
                load_config(overrides={"tests": {name: {"options": opts}}})

    def test_soak_and_replay_have_distinct_failure_categories(self):
        cfg = MoziaConfig()
        summary = {"cases": [{"metrics": {"latency": value}} for value in [1, 1.5]]}
        drift = PERFORMANCE_TESTS["soak"].evaluate(
            cfg, {"max_drift": 0.25}, summary, None
        )
        self.assertEqual(drift["category"], "threshold")
        trace = {"cases": [{"parameters": {"rows": 3}, "metrics": {"requests": 2}}]}
        mismatch = PERFORMANCE_TESTS["replay"].evaluate(cfg, {}, trace, None)
        self.assertEqual(mismatch["category"], "validation")

    @patch("mozia_infer.performance.stress._recover", return_value=False)
    def test_failed_recovery_preserves_earlier_error(self, recover):
        timeout = failure(ErrorType.TIMEOUT, "deadline")
        summary = {}
        result = PERFORMANCE_TESTS["stress"].evaluate(
            MoziaConfig(), {}, summary, timeout
        )
        self.assertFalse(summary["recovered"])
        self.assertEqual(result, timeout)

    def test_old_executor_imports_use_current_implementations(self):
        from mozia_infer import acceptance
        from mozia_infer.executors import acceptance as legacy_acceptance
        from mozia_infer.executors import performance

        self.assertIs(legacy_acceptance.execute, acceptance.execute)
        self.assertIs(performance.execute, engine.execute)
