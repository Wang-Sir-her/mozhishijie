import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from jinja2 import TemplateNotFound

from mozia_infer.analysis.bundle import compute
from mozia_infer.runner import run_tests


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'config.json'
        fixture = Path(__file__).resolve().parents[1] / 'fixtures' / 'fake_engine.py'
        self.settings = dict(target=dict(server_type='mock'), tests={'matrix': {}},
                             execution=dict(inference_perf_command=f'"{sys.executable}" "{fixture}"',
                                            env={'MOZIA_TEST_MODE': 'computed'}))
        self.path.write_text(json.dumps(self.settings))

    def test_detached_raw(self):
        result, = run_tests(self.path, render=False)
        self.assertEqual(result.status, 'passed')
        directory = Path(result.output_directory)
        for filename in ('report.json', 'report.html'):
            self.assertFalse((directory / filename).exists())
        raw = (directory / 'raw').rename(self.root / 'isolated')
        self.path.unlink()
        self.assertEqual(compute(raw)['points'][0]['metrics']['decode'], 50)
        (raw / 'case-0001' / 'summary_lifecycle_metrics.json').unlink()
        with self.assertRaises(FileNotFoundError):
            compute(raw)

    def test_offline_soak_rechecks_drift(self):
        self.settings['tests'] = {'soak': {'options': {'seconds': 4, 'window_seconds': 2, 'max_drift': .1}}}
        self.path.write_text(json.dumps(self.settings))
        result, = run_tests(self.path, render=False)
        raw = Path(result.output_directory) / 'raw'
        self.assertEqual(compute(raw)['status'], 'passed')
        for path in (raw / 'case-0002').glob('*_lifecycle_metrics.json'):
            if path.name.startswith(('summary_', 'stage_')):
                metrics = json.loads(path.read_text())
                metrics['successes']['latency']['request_latency']['mean'] = .5
                path.write_text(json.dumps(metrics))
        recalculated = compute(raw)
        self.assertEqual(recalculated['status'], 'failed')
        self.assertEqual(recalculated['category'], 'threshold')

    def test_render_failure_is_distinct(self):
        with patch('mozia_infer.reports.runtime.render', side_effect=TemplateNotFound('missing')):
            self.settings['tests'] = {'soak': {'options': {'seconds': 2}}}
            self.path.write_text(json.dumps(self.settings))
            measured, delivery = run_tests(self.path)
        self.assertEqual(measured.status, 'passed')
        self.assertEqual(delivery.category, 'report')
        directory = Path(measured.output_directory)
        self.assertEqual(json.loads((directory / 'run-summary.json').read_text())['status'], 'passed')
        self.assertEqual(compute(directory / 'raw')['status'], 'passed')

    @unittest.skipUnless(os.name == 'posix', 'POSIX process groups')
    def test_sigterm_stops_worker(self):
        worker = self.root / 'worker.py'
        worker.write_text('import os,sys,time\nfrom pathlib import Path\n'
                          'if "--help" in sys.argv: print("--config_file"); sys.exit()\n'
                          'Path("pid").write_text(str(os.getpid()))\ntime.sleep(15)\n')
        self.settings['execution']['inference_perf_command'] = f'"{sys.executable}" "{worker}"'
        self.path.write_text(json.dumps(self.settings))
        with subprocess.Popen([sys.executable, '-m', 'mozia_infer.cli', 'run', str(self.path),
                               '--format', 'json'], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 7
                while not (self.root / 'pid').exists() and time.monotonic() < deadline and process.poll() is None:
                    time.sleep(.05)
                self.assertTrue((self.root / 'pid').exists())
                child = int((self.root / 'pid').read_text())
                process.send_signal(signal.SIGTERM)
                output, errors = process.communicate(timeout=7)
                self.assertEqual(process.returncode, 143, errors)
                self.assertEqual(json.loads(output)[-1]['status'], 'cancelled')
                with self.assertRaises(ProcessLookupError):
                    os.kill(child, 0)
            finally:
                if process.poll() is None:
                    process.kill()
