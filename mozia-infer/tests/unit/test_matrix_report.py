import unittest
from copy import deepcopy
from pathlib import Path

from jsonschema import Draft202012Validator

from mozia_infer.reports.common import ROOT, load
from mozia_infer.reports.matrix import aggregate, prepare, render, resource_rows, summarize
from mozia_infer.reports.matrix_analysis import tradeoff


EXAMPLE = Path(__file__).resolve().parents[2] / 'examples/reports/matrix.json'


class MatrixReportTest(unittest.TestCase):
    def setUp(self):
        self.data = load(EXAMPLE)
        self.point = self.data['points'][0]
        self.run = self.point['rounds'][0]

    def test_example(self):
        Draft202012Validator.check_schema(load(ROOT / 'matrix.schema.json'))
        Draft202012Validator.check_schema(load(ROOT / 'matrix-report.schema.json'))
        report = prepare(self.data)
        self.assertEqual(report['totals']['rounds'], 14)
        self.assertEqual(len(resource_rows(self.data['points'])), 6)
        self.assertEqual({grid['output'] for grid in report['matrices']}, {64})
        self.assertEqual({point['output_tokens'] for point in report['points']}, {64, 128})
        html = render(self.data)
        for label in ('模拟数据', '显存不足', '性能曲线', 'class="absent"', 'class="trend"'):
            self.assertIn(label, html)
        self.assertEqual(html.count('class="sheet report"'), 10)
        for section in ('latency', 'scaling', 'tradeoff', 'engine', 'mtp'):
            self.assertIn(f'id="{section}"', html)
        self.assertEqual(html.count('class="panel"'), 2)
        self.assertNotIn('重复测试波动', html)
        self.assertEqual(len(report['usage']['points']), 10)
        self.assertEqual(html.count('class="gpu-trend"'), 2)

    def test_report_contract_cannot_embed_request_data(self):
        self.data['info']['environment']['PRIVATE'] = 'never-export-me'
        report = aggregate(self.data)
        self.assertNotIn('never-export-me', str(report))
        self.assertEqual(render(report), render(self.data))
        report['points'][0]['rounds'] = self.point['rounds']
        with self.assertRaisesRegex(ValueError, '统计报告规范'):
            render(report)

    def test_gpu_curves(self):
        group, = prepare(self.data)['usage']['curves']
        self.assertEqual((group['inputs'], group['output']), (8192, 64))
        self.assertEqual(group['labels'], [1, 2, 4, 8])
        util, memory = group['charts']
        self.assertEqual(util['samples'], [41, 63, 86.75, None])
        self.assertEqual(memory['samples'], [21528 / 1024, 26040 / 1024, 35048 / 1024, None])

    def test_mtp_weighting_and_invalid_counts(self):
        self.data['points'] = [self.point]
        second = deepcopy(self.run)
        self.point['rounds'].append(second)
        second['mtp'] = dict(draft_tokens=30, accepted_tokens=0, verification_steps=10)
        stats = prepare(self.data)['points'][0]['mtp']
        self.assertAlmostEqual(stats['rate'], 100 * 79 / 150)
        self.assertAlmostEqual(stats['length'], 79 / 50)
        second['mtp']['accepted_tokens'] = 31
        with self.assertRaisesRegex(ValueError, 'MTP'):
            prepare(self.data)
        del second['mtp']
        self.assertIsNone(prepare(self.data)['points'][0]['mtp'])

    def test_mtp_disabled_or_no_drafts(self):
        self.data['points'] = [self.point]
        self.run['mtp'] = dict(draft_tokens=0, accepted_tokens=0, verification_steps=0)
        self.assertIsNone(prepare(self.data)['points'][0]['mtp'])
        self.data['config'].pop('mtp_enabled')
        with self.assertRaisesRegex(ValueError, 'mtp_enabled'):
            prepare(self.data)
        del self.run['mtp']
        html = render(self.data)
        self.assertNotIn('id="mtp"', html)
        self.assertNotIn('MTP 接受率', html)

    def test_engine_and_scaling(self):
        analysis = prepare(self.data)['analysis']
        engine = analysis['engine'][1]['rows']
        self.assertEqual(engine[1], {})
        self.assertEqual(engine[2], dict(kv_pct=23, waiting=1, preemptions=0))
        self.assertEqual(engine[3]['preemptions'], 1)
        lines = analysis['scaling'][1]['chart']['lines']
        self.assertIsNone(lines['实测'][1])
        self.assertEqual(lines['理想'][3], lines['实测'][0] * 8)
        self.data['points'] = self.data['points'][1:4]
        self.assertFalse(prepare(self.data)['analysis']['scaling'])

    def test_tradeoff_keeps_frontier_without_recommendations(self):
        series = {level: dict(metrics=dict(decode=speed, output=total))
                  for level, speed, total in [(1, 10, 10), (2, 8, 18), (4, 4, 20), (8, 3, 19)]}
        result = tradeoff(series)
        self.assertEqual(result['frontier'], [(10, 10), (8, 18), (4, 20)])
        self.assertNotIn((3, 19), result['frontier'])
        series[2]['metrics'].update(decode=7, output=15)
        self.assertIn((7, 15), tradeoff(series)['frontier'])
        self.assertNotIn('候选拐点', render(self.data))

    def test_tradeoff_orders_by_concurrency_even_with_ties_and_gaps(self):
        points = []
        for level in (16, 2, 8, 1):
            point = deepcopy(self.point)
            point['concurrency'] = level
            if level == 8:
                point['rounds'] = [dict(status='oom', requests=8)]
            if level == 16:
                point['rounds'][0]['duration_s'] *= 2
            points.append(point)
        self.data['points'] = points
        group, = prepare(self.data)['analysis']['frontier']
        self.assertEqual(group['labels'], [1, 2, 8, 16])
        self.assertEqual(group['pairs'][1], group['pairs'][2])
        self.assertNotIn(8, group['pairs'])
        self.assertLess(group['pairs'][16][1], group['pairs'][2][1])
        chart = render(self.data).split('id="tradeoff"')[1].split('</section>')[0]
        self.assertLess(chart.index('并发 1 ·'), chart.index('并发 2 ·'))
        self.assertLess(chart.index('并发 2 ·'), chart.index('并发 16 ·'))
        self.assertRegex(chart, r'd="M[0-9. ]+L[0-9. ]+M[0-9. ]+"')

    def test_summary_rates_without_matrix(self):
        for size in (1, 4):
            with self.subTest(size=size):
                html = render({**self.data, 'points': self.data['points'][:size]})
                self.assertNotIn('id="matrix"', html)
                summary = html.split('id="summary"')[1]
                for label in ('Prefill', '每路 Decode', '输入吞吐', '输出吞吐', '总吞吐', '请求吞吐'):
                    self.assertIn(f'<th>{label}</th>', summary)
                self.assertIn('<td>9660.38</td><td>64.58</td><td>858.34</td>'
                              '<td>53.65</td><td>911.99</td><td>0.84</td>', summary)

    def test_tail_sample_mark(self):
        self.data['points'] = [self.point]
        for size, expected in [(99, '99*'), (100, '99')]:
            self.run['successful'][0]['itl_ms'] = list(range(1, size + 1))
            self.run['successful'][1].pop('itl_ms', None)
            chart = render(self.data).split('ITL　相邻 token 间隔')[1].split('</figure>')[0]
            self.assertIn(f'>{expected}</span>', chart)

    def test_coverage_is_per_device_metric_and_unique_point(self):
        gpu = dict(kind='gpu', device='card', metrics=dict(util_pct=[0], power_w=[100]))
        self.run['resources'] = [gpu]
        self.point['rounds'].append(deepcopy(self.run))
        self.data['points'][1]['rounds'][0]['resources'] = [dict(kind='gpu', device='card', metrics=dict(util_pct=[70]))]
        self.data['points'][2]['rounds'] = [dict(status='oom', requests=3, resources=[gpu])]
        self.data['points'] = self.data['points'][:3]
        rows = prepare(self.data)['usage']['rows']
        self.assertEqual({row['metric']: row['covered'] for row in rows}, {'util_pct': 2, 'power_w': 1})

    def test_resource_gaps_and_failed_samples(self):
        points = [point for point in self.data['points'] if point['input_tokens'] == 8192]
        samples = points[1]['rounds'][0].pop('resources')
        points[3]['rounds'][0]['resources'] = samples
        group, = prepare(self.data)['usage']['curves']
        self.assertEqual(group['charts'][0]['samples'], [41, None, 86.75, None])
        points[2]['rounds'][0].pop('resources')
        self.assertNotIn('class="gpu-trend"', render(self.data))

    def test_single_point_and_missing_metrics(self):
        self.data['points'] = [self.point]
        self.point['concurrency'] = 3
        self.point['rounds'] = [dict(status='ok', requests=1, duration_s=2,
                                     successful=[dict(input_tokens=20, output_tokens=1, ttft_ms=12)])]
        metrics = prepare(self.data)['points'][0]['metrics']
        self.assertEqual(metrics, dict(input=10, output=0.5, total=10.5, rps=0.5, TTFT=12))
        html = render(self.data)
        self.assertIn('<td>—</td><td>—</td><td>10</td><td>0.5</td><td>10.5</td><td>0.5</td>', html)
        for section in ('single', 'curves', 'matrix', 'resources'):
            self.assertNotIn(f'id="{section}"', html)

    def test_sparse_curve_and_efficiency(self):
        report = prepare(self.data)
        group = report['concurrency'][0]
        self.assertEqual(group['labels'], [1, 2, 4, 8])
        self.assertIsNone(group['charts'][0]['lines'][4096][1])
        points = {point['coords'][2]: point['metrics'] for point in report['points']
                  if point['coords'][:2] == (4096, 64)}
        self.assertAlmostEqual(points[4]['efficiency'], 25 * points[4]['output'] / points[1]['output'])

    def test_repeat_and_pooled_samples(self):
        self.data['points'] = [self.point]
        self.point['rounds'] = [dict(status='ok', requests=len(times), duration_s=seconds,
                                     prefill=dict(tokens=40, execution_ms=20),
                                     successful=[dict(input_tokens=10, output_tokens=3, ttft_ms=time,
                                                      decode_ms=40, itl_ms=[10, 30]) for time in times])
                                for times, seconds in [([10], 1), ([20, 30], 1), ([100], 2)]]
        point = prepare(self.data)['points'][0]
        self.assertEqual(point['metrics']['output'], 3)
        self.assertEqual(summarize(self.point)['spans']['output'], (1.5, 6))
        self.assertEqual(point['metrics']['decode'], 50)
        self.assertEqual(point['metrics']['prefill'], 2000)
        self.assertEqual(point['metrics']['TPOT'], 20)
        self.assertEqual(point['latency']['TTFT']['p50'], 20)
        self.assertEqual(point['latency']['TTFT']['p99'], 100)
        self.assertEqual(point['latency']['ITL']['count'], 8)

    def test_partial_and_not_run_are_not_ranked(self):
        self.data['points'] = [self.point]
        self.run.update(status='partial', requests=3)
        self.point['rounds'].append(dict(status='not_run', requests=3))
        report = prepare(self.data)
        self.assertEqual(report['totals']['successful_rounds'], 0)
        self.assertAlmostEqual(summarize(self.point)['rounds'][0]['rates']['rps'], 2 / self.run['duration_s'])
        html = render(self.data)
        for label in ('部分成功', '未执行', '0 / 2'):
            self.assertIn(label, html)
        self.assertNotIn('逐轮吞吐', html)

    def test_resource_counts_and_duplicate_device(self):
        self.data['points'] = [self.point]
        resource = dict(kind='network', device='eth0', metrics=dict(rx_mbps=[2, 4], drops=3))
        self.run['resources'] = [resource]
        samples, counter = resource_rows(self.data['points'])['network']
        self.assertEqual(samples['stats']['mean'], 3)
        self.assertEqual(counter['delta'], 3)
        self.run['resources'].append(resource)
        with self.assertRaises(ValueError):
            prepare(self.data)

    def test_bad_observations(self):
        self.data['points'] = [self.point]
        for change in [dict(actual='优秀'), dict(duration_s=0), dict(duration_s=float('nan')),
                       dict(requests=3), dict(status='partial'), dict(status='oom')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.point['rounds'] = [{**self.run, **change}]
                prepare(self.data)
        self.point['rounds'] = [self.run]
        self.data['points'].append(deepcopy(self.point))
        with self.assertRaisesRegex(ValueError, '重复工况'):
            prepare(self.data)

    def test_escape_and_redaction(self):
        self.data['points'] = [self.point]
        self.data['config']['source'] = '<script>unsafe()</script>'
        self.data['info']['environment']['PRIVATE'] = 'sensitive-value'
        html = render(self.data)
        self.assertIn('&lt;script&gt;unsafe()', html)
        self.assertNotIn('<script>unsafe()', html)
        self.assertNotIn('sensitive-value', html)
