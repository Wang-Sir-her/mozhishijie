import unittest

from pathlib import Path

from jsonschema import Draft202012Validator

from mozia_infer.reports.acceptance import ROOT, load, prepare, render


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.data = load(Path(__file__).resolve().parents[2] / 'examples/reports/acceptance.json')

    def test_sample(self):
        report = prepare(self.data)
        self.assertEqual(report['total']['counts'], {'pass': 39, 'fail': 1, 'not_run': 1, 'disabled': 2})
        self.assertEqual(report['total']['rate'], '95.1%')
        self.assertEqual(report['total']['verdict'], 'fail')
        html = render(self.data)
        self.assertEqual(html.count('id="case-'), 43)
        self.assertEqual(html, render(self.data))

    def test_missing_and_disabled(self):
        self.data['results'] = {}
        report = prepare(self.data)
        self.assertEqual(report['total']['verdict'], 'not_run')
        self.assertEqual(report['total']['counts']['not_run'], 41)
        self.data['disabled'] = [row['key'] for row in report['rows']]
        self.assertEqual(prepare(self.data)['total']['verdict'], 'disabled')
        self.assertEqual(prepare(self.data)['total']['rate'], '—')

    def test_all_pass_and_escaping(self):
        tool = self.data['results']['single-tool']
        tool.update(status='pass', actual={'tool':'query_inventory','arguments_valid':True,'limit_type':'integer'})
        tool['observations'][0]['raw_output'] = '<script>test</script>'
        self.data['results']['effort'] = {'status':'pass','actual':{'levels':['low','high']}}
        self.assertEqual(prepare(self.data)['total']['verdict'], 'pass')
        self.assertIn('&lt;script&gt;test&lt;/script&gt;', render(self.data))

    def test_reject_invalid_records(self):
        for change in [{'conclusion': '通过'}, {'suite': 'other'}, {'results': {'audio': {}}},
                       {'results': {'stop': {'status': 'pass'}}}, {'results': {'dialog': {'status': 'unknown'}}}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare({**self.data, **change})

    def test_long_evidence_and_repeated_requests(self):
        command = 'demo-engine serve\n' + ' --setting some-long-value\n' * 160 + ' --limit 1024'
        self.data['info']['startup'] = command
        case = self.data['results']['context']
        evidence = '长文本记录' * 1200
        case['observations'] = [{'input_tokens': 0, 'raw_output': '观测记录'} for _ in range(55)]
        case['observations'][0]['raw_output'] = evidence
        html = render(self.data)
        self.assertIn(command, html)
        self.assertIn(evidence, html)
        self.assertIn('55 条观测', html)
        self.assertEqual(prepare(self.data)['total']['executed'], 40)

    def test_credentials_and_uncollected_fields(self):
        self.data['info'] = {'startup': 'ACCESS_TOKEN=private-value demo --api-key "private value" --max-tokens 2048'}
        html = render(self.data)
        self.assertNotIn('private', html)
        self.assertIn('--max-tokens 2048', html)
        self.assertIn('未采集', html)

    def test_core_fields(self):
        facts = prepare(self.data)['facts']
        self.assertEqual(sum(map(len, facts.values())), 22)
        self.assertEqual(facts['测试信息'][-1][1], self.data['suite'])
        for key, value in [('context', '131072 token'), ('max_sequences', '32 路'),
                           ('gpu_count', False), ('vram_gib', -1), ('snapshot', '说明')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                prepare({**self.data, 'info': {key: value}})

    def test_invalid_observations(self):
        for record in [{'actual': 'ok'}, {'input': 'missing output'}, {'raw_output':'ok','advice':'text'},
                       {'http': 200, 'parameters': 'temperature=0'}, {'duration_ms': -1}]:
            self.data['results']['context']['observations'] = [record]
            with self.assertRaises(ValueError):
                prepare(self.data)

    def test_schema_covers_suite_and_sample(self):
        schema = load(ROOT / 'results.schema.json')
        Draft202012Validator.check_schema(schema)
        keys = {row['key'] for row in prepare(self.data)['rows']}
        self.assertEqual(keys, set(schema['properties']))
        for key in keys:
            self.assertIs(schema['$defs'][key]['additionalProperties'], False)
        html = render(self.data)
        self.assertIn('输出：32 token', html)
        self.assertIn('停止原因：length', html)
        self.assertIn('串话：0', html)
        self.assertIn('参数有效：否', html)

    def test_strict_metrics(self):
        for key, actual in [
            ('limit', '32 token · length'), ('limit', {}),
            ('limit', {'output_tokens': '32', 'finish_reason': 'length'}),
            ('limit', {'output_tokens': 32, 'finish_reason': '任意文本'}),
            ('dialog', {'matched': 1}), ('dialog', {'matched': True, 'analysis':'text'}),
            ('top-p', {'top_p': 1.1}), ('temperature', {'temperatures': [0, float('nan')]}),
            ('isolation', {'requests':16, 'completed':12, 'matched':15, 'cross_contamination':0}),
        ]:
            with self.subTest(key=key, actual=actual), self.assertRaises(ValueError):
                prepare({**self.data, 'results': {key: {'status':'pass', 'actual':actual}}})

    def test_not_run_has_no_observation(self):
        for extra in [{'actual': {'matched': False}}, {'observations': [{'http': 200}]}]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                prepare({**self.data, 'results': {'dialog': {'status': 'not_run', **extra}}})

    def test_deployment_environment(self):
        self.data['info']['environment'].update({'MODEL_API_KEY': 'private-value',
                                               'CUSTOM': 'private-value',
                                               'NCCL_DEBUG': 'private-value'})
        html = render(self.data)
        self.assertIn('CUDA_VISIBLE_DEVICES=0,1,2,3', html)
        self.assertIn('MODEL_API_KEY=[已隐藏]', html)
        self.assertNotIn('private-value', html)
        for invalid in ['env', {'BAD NAME': 'test'}, {'OMP_NUM_THREADS': '1\nKEY=value'}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.data['info']['environment'] = invalid
                prepare(self.data)
