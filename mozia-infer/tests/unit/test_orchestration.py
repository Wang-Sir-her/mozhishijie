import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mozia_infer import accuracy, monitoring
from mozia_infer.artifacts import write_json
from mozia_infer.config import ConfigError, load_config
from mozia_infer.performance.engine import build_config
from mozia_infer.performance.soak import Soak, split_windows
from mozia_infer.performance.sweep import classify, execute_sweep
from mozia_infer.reports.bundle import generate
from mozia_infer.runner import run_test


def sweep_config(**options):
    native = {'load': {'type': 'constant', 'sweep': {
        'type': 'linear', 'num_requests': 80, 'num_stages': 2, 'stage_duration': 30}},
        'report': {'goodput': {'constraints': {'ttft': 2}}}}
    return load_config(overrides={'tests': {'capacity': {'options': options, 'inference_perf': native}}})


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_sweep_and_verification_do_not_override_each_other(self):
        config = sweep_config()
        first = build_config(config, 'capacity', self.root)
        second = build_config(config, 'capacity', self.root, {'load': {'stages': [{'rate': 2, 'duration': 60}]}})
        self.assertNotIn('stages', first['load'])
        self.assertNotIn('sweep', second['load'])
        for key in ('input_distribution', 'output_distribution'):
            self.assertGreaterEqual(first['data'][key]['total_count'], 80)
            self.assertNotIn('total_count', second['data'][key])
        self.assertEqual(second['report']['goodput']['constraints'], {'ttft': 2})
        with self.assertRaises(ConfigError):
            sweep_config(overload={'rate': 10, 'max_rate': 5, 'seconds': 5, 'window_seconds': 5})

    def test_insufficient_offered_load_and_missing_rate(self):
        limits = dict(load=.95, attainment=.99, success=.999)
        self.assertEqual(classify({}, limits, 30), 'missing')
        self.assertEqual(classify(dict(requested_rate=2, achieved_rate=.5, send_duration=30,
                                       requests=15), limits, 30), 'invalid')

    def test_fallback_and_recovery(self):
        config = sweep_config(overload={'rate': 12, 'max_rate': 12, 'seconds': 20, 'window_seconds': 30})
        for recovery, expected in [(True, 'passed'), (False, 'failed')]:
            def run_case(config, name, folder, cwd, plan, timeout):
                stages = plan.get('load', {}).get('stages', [{'rate': 2, 'duration': 30}, {'rate': 4, 'duration': 30}])
                rows = []
                for stage in stages:
                    rate = stage['rate']
                    duration = stage['duration']
                    passed = rate != 12 and not (duration == 600 and rate == 4)
                    if len(stages) == 3 and not recovery:
                        passed = False
                    rows.append(dict(requested_rate=rate, achieved_rate=rate, requests=rate*duration,
                                     successes=rate*duration if passed else 0, error_rate=0 if passed else 1,
                                     attainment=1 if passed else 0, send_duration=duration))
                return dict(metrics={'stages':rows}, status='passed', return_code=0)

            directory = self.root/expected
            result = execute_sweep(config, directory, self.root, run_case, None)
            report = json.loads((directory/'performance-summary.json').read_text())
            self.assertEqual((report['candidate_rps'],report['capacity_rps']), (4,2))
            self.assertEqual(result['status'], expected)

    def test_soak_exposes_empty_window(self):
        path = self.root/'requests.json'
        write_json(path, [dict(start_time=100+offset, scheduled_time=100+offset, error=None,
                              computed_metrics={'output_tokens':12, 'request_latency':.25}) for offset in (0,2)])
        rows = split_windows(path, dict(seconds=3,window_seconds=1), dict(requests=2))
        self.assertEqual([row['status'] for row in rows], ['pass','invalid','pass'])

    def test_soak_checks_total_load_and_rejects_late_starts(self):
        path = self.root / 'requests.json'
        options = dict(seconds=2, window_seconds=1, rate=2, continuous=True)
        entries = [dict(start_time=offset, scheduled_time=offset, error=None,
                        computed_metrics={'output_tokens': 3, 'request_latency': .1}) for offset in (0, 1)]
        write_json(path, entries)
        rows = split_windows(path, options, dict(requests=2))
        self.assertEqual([row['status'] for row in rows], ['pass', 'pass'])
        summary = {'cases': [{'metrics': {'windows': rows}}]}
        self.assertEqual(Soak().evaluate(None, options, summary, None)['category'], 'validation')
        entries[-1]['start_time'] = 2.1
        write_json(path, entries)
        with self.assertRaisesRegex(ValueError, 'timestamp'):
            split_windows(path, options, dict(requests=2))

    def test_sweep_rejects_truncated_stages(self):
        def truncated(*args):
            return dict(status='passed', metrics={'stages': []})

        result = execute_sweep(sweep_config(), self.root, self.root, truncated, None)
        self.assertEqual(result['category'], 'validation')

    def test_required_monitor_blocks_run(self):
        path = self.root / 'monitor.yaml'
        write_json(path, dict(target={'model':'demo','server_type':'mock'},
                   monitoring=dict(url='http://127.0.0.1:9090', required=True, queries={'CPU':'cpu'}),
                   tests={'accuracy': {}}))
        with patch.object(accuracy, 'check_engine', return_value='test'), \
                patch('mozia_infer.workflows.accuracy.execute', return_value={'status':'passed'}), \
                patch.object(monitoring, 'query_range', return_value=[]):
            result = run_test(path, 'accuracy')
        self.assertEqual(result.category, 'validation')
        report = json.loads((Path(result.output_directory) / 'report.json').read_text())
        self.assertEqual(report['status'], 'failed')
        self.assertIsNone(report['resources']['CPU']['peak'])
        folder = Path(result.output_directory)
        generate(folder / 'report.json', self.root / 'redrawn.html')
        self.assertEqual((folder / 'report.html').read_bytes(), (self.root / 'redrawn.html').read_bytes())

    def test_optional_monitor_missing_not_zero(self):
        with patch.object(monitoring, 'query_range', side_effect=OSError):
            result = monitoring.collect({'queries':{'CPU':'cpu'}}, self.root, 10, 20)
        self.assertIsNone(result['CPU']['mean'])
        self.assertFalse(result['CPU']['complete'])

    def test_evalscope_regression_and_reproducible_html(self):
        sample = {'messages':[{'role':'user','content':'question'}], 'target':['answer']}
        def fake_eval(command, cwd, env, timeout, stdout, stderr):
            raw = stdout.parent
            reports = raw/'reports'/'candidate'
            reviews = raw/'reviews'/'candidate'
            reports.mkdir(parents=True)
            reviews.mkdir(parents=True)
            identity = {'name':'accuracy'}
            write_json(reports/'gsm8k.json', dict(schema_version=2, dataset_name='gsm8k',
                       primary_metric_identity=identity, metrics=[dict(identity=identity,score=.8)],
                       execution_summary=dict(incomplete=False,requested=1,succeeded=1,errored=0)))
            (reviews/'gsm8k_main.jsonl').write_text(json.dumps(sample))
            return 0

        path = self.root/'config.yaml'
        with patch.object(accuracy,'launch',fake_eval), patch.object(accuracy,'check_engine',return_value='test'), \
                patch.object(accuracy,'executable',return_value='evalscope'), patch('mozia_infer.environment._engine') as perf:
            def start(**options):
                write_json(path,dict(target={'model':'demo','server_type':'mock'},tests={'accuracy':{'options':options}}))
                return run_test(path,'accuracy')

            first = start()
            self.assertEqual(first.status,'passed', first.error)
            folder = Path(first.output_directory)
            generate(folder/'report.json', self.root/'new.html')
            self.assertEqual((folder/'report.html').read_bytes(), (self.root/'new.html').read_bytes())
            baseline = str(folder/'accuracy.json')
            self.assertEqual(start(baseline=baseline).status,'passed')
            self.assertEqual(start(min_scores={'gsm8k':.9}).category,'threshold')
            sample['target'] = ['different']
            self.assertEqual(start(baseline=baseline).category,'validation')
            perf.assert_not_called()
