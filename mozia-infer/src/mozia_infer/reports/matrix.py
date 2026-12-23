from collections import defaultdict
from datetime import date
from math import ceil
from statistics import mean, median

from jsonschema import Draft202012Validator

from .common import ROOT, basic_info, environment_lines, load, template_environment, text, validate_numbers
from .covers import cover
from .matrix_analysis import comparisons, engine_metrics, latency_charts, mtp_metrics, tradeoff


VERSION = 'matrix-1.0.0'
REPORT_VERSION = 'matrix-report-1.0.0'
STATUS = {'ok': '成功', 'partial': '部分成功', 'oom': '显存不足', 'timeout': '超时',
          'request_error': '请求错误', 'not_run': '未执行'}
LATENCY = ('TTFT', 'TPOT', 'ITL', 'E2E')
RATES = {'input': '输入', 'output': '输出', 'total': '总吞吐', 'rps': '请求', 'prefill': 'Prefill', 'decode': '每路 Decode'}
RESOURCES = {'gpu': 'GPU', 'cpu': 'CPU', 'memory': '内存', 'network': '网络', 'disk': '磁盘', 'engine': '推理引擎'}


def distribution(samples):
    ordered = sorted(samples)
    if not ordered:
        return None
    return dict(count=len(ordered), mean=mean(ordered), maximum=ordered[-1],
                **{f'p{percent}': ordered[ceil(percent * len(ordered) / 100) - 1] for percent in (50, 95, 99)})


def timings(requests):
    values = defaultdict(list)
    for request in requests:
        for key in ('ttft_ms', 'e2e_ms'):
            if key in request:
                values[key[:-3].upper()].append(request[key])
        values['ITL'].extend(request.get('itl_ms', []))
        duration = request.get('decode_ms')
        intervals = request['output_tokens'] - 1
        if intervals > 0 and duration:
            values['TPOT'].append(duration / intervals)
            values['decode'].append(1000 * intervals / duration)
    return values


def measure(run):
    requests = run['successful']
    if run['status'] == 'ok' and len(requests) != run['requests']:
        raise ValueError('成功轮次的请求明细数必须等于正式请求数')
    if run['status'] == 'partial' and len(requests) >= run['requests']:
        raise ValueError('部分成功轮次的成功数必须小于正式请求数')
    duration = run['duration_s']
    inputs = sum(request['input_tokens'] for request in requests)
    outputs = sum(request['output_tokens'] for request in requests)
    rates = dict(input=inputs / duration, output=outputs / duration,
                 total=(inputs + outputs) / duration, rps=len(requests) / duration)
    if 'prefill' in run:
        prefill = run['prefill']
        rates['prefill'] = prefill['tokens'] * 1000 / prefill['execution_ms']
    samples = timings(requests)
    if samples['decode']:
        rates['decode'] = mean(samples['decode'])
    return rates, samples


def summarize(point):
    rates, samples = defaultdict(list), defaultdict(list)
    rounds = []
    for number, run in enumerate(point['rounds'], 1):
        row = dict(number=number, status=run['status'], requests=run['requests'],
                   duration=run.get('duration_s'), rates={}, decode_count=0)
        rounds.append(row)
        if run['status'] in ('ok', 'partial'):
            row['rates'], observed = measure(run)
            row['successful'] = len(run['successful'])
            row['decode_count'] = len(observed['decode'])
            if run['status'] == 'partial':
                continue
            for metric, value in row['rates'].items():
                rates[metric].append(value)
            for metric, values in observed.items():
                samples[metric].extend(values)
    latency = {key: distribution(samples[key]) for key in LATENCY if samples[key]}
    metrics = {key: median(values) for key, values in rates.items()}
    for metric, stats in latency.items():
        metrics[metric] = stats['p95']
    return dict(coords=(point['input_tokens'], point['output_tokens'], point['concurrency']),
                rounds=rounds, metrics=metrics, latency=latency, decode_count=len(samples['decode']),
                spans={key: (min(values), max(values)) for key, values in rates.items() if len(values) > 1},
                errors=list(dict.fromkeys(run['status'] for run in rounds if run['status'] != 'ok')))


def resource_rows(points):
    groups = defaultdict(list)
    for point in points:
        for number, run in enumerate(point['rounds'], 1):
            devices = set()
            for resource in run.get('resources', []):
                kind, device = resource['kind'], text(resource['device'], 'device')
                if (kind, device) in devices:
                    raise ValueError('同一轮次的资源设备重复')
                devices.add((kind, device))
                for metric, value in resource['metrics'].items():
                    samples = isinstance(value, list)
                    groups[kind].append(dict(coords=(point['input_tokens'], point['output_tokens'], point['concurrency']),
                                             number=number, device=device, metric=metric,
                                             stats=distribution(value) if samples else None,
                                             delta=None if samples else value))
    return {kind: groups[kind] for kind in RESOURCES if groups[kind]}


def curves(points, axis):
    groups = defaultdict(lambda: defaultdict(dict))
    fixed = 2 if axis == 0 else 0
    for point in points:
        coords = point['coords']
        groups[coords[1]][coords[fixed]][coords[axis]] = point['metrics']
    for output, series in sorted(groups.items()):
        labels = sorted({label for group in series.values() for label in group})
        constants = [key for key in sorted(series) if sum(map(bool, series[key].values())) >= 2]
        for start in range(0, len(constants), 5):
            batch = constants[start:start + 5]
            charts = []
            for key, name, unit in [('output', '输出吞吐', 'token/s'), ('decode', '每路 Decode', 'token/s/user'),
                                    ('TTFT', '首字延迟 P95', 'ms')]:
                lines = {constant: [series[constant].get(label, {}).get(key) for label in labels]
                         for constant in batch}
                values = [value for line in lines.values() for value in line if value is not None]
                if values:
                    charts.append(dict(title=name, unit=unit, lines=lines, ceiling=max(values) or 1))
            yield dict(output=output, axis=axis, labels=labels, constants=batch, charts=charts)


def gpu_observations(point):
    samples = defaultdict(list)
    for run in point['rounds']:
        if run['status'] == 'ok':
            for resource in run.get('resources', []):
                if resource['kind'] == 'gpu':
                    for key in ('util_pct', 'memory_mib'):
                        samples[key].extend(resource['metrics'].get(key, []))
    return dict(util=mean(samples['util_pct']) if samples['util_pct'] else None,
                memory=max(samples['memory_mib']) / 1024 if samples['memory_mib'] else None)


def gpu_curves(points):
    groups = defaultdict(dict)
    axes = defaultdict(set)
    for point in points:
        inputs, output, concurrency = point['coords']
        axes[output].add(concurrency)
        groups[output, inputs][concurrency] = point['gpu']
    for (output, inputs), series in sorted(groups.items()):
        labels = sorted(axes[output])
        charts = []
        for key, title, unit in [('util', 'GPU 平均利用率', '%'), ('memory', '单卡峰值显存', 'GiB')]:
            values = [series.get(label, {}).get(key) for label in labels]
            observed = [value for value in values if value is not None]
            if len(observed) >= 2:
                limit = 100 if key == 'util' else max(1, ceil(max(observed) / 5) * 5)
                charts.append(dict(title=title, unit=unit, samples=values, limit=limit))
        if charts:
            yield dict(inputs=inputs, output=output, labels=labels, charts=charts)


def resource_summary(points, info):
    selected = {'gpu': ('util_pct', 'memory_mib', 'power_w'), 'engine': ('kv_pct',),
                'cpu': ('util_pct',), 'memory': ('used_gib', 'util_pct')}
    samples = defaultdict(list)
    coverage = defaultdict(set)
    observed = set()
    for point in points:
        coords = (point['input_tokens'], point['output_tokens'], point['concurrency'])
        for index, run in enumerate(point['rounds']):
            if run['status'] != 'ok':
                continue
            for resource in run.get('resources', []):
                kind = resource['kind']
                for metric in selected.get(kind, ()):
                    if metric in resource['metrics']:
                        key = kind, metric, text(resource['device'], 'device')
                        observed.add((coords, index))
                        coverage[key].add(coords)
                        samples[key].extend(resource['metrics'][metric])
    rows = []
    for (kind, metric, device), values in samples.items():
        if metric == 'memory_mib':
            values = [value / 1024 for value in values]
        rows.append(dict(kind=kind, metric=metric, device=device, stats=distribution(values),
                         covered=len(coverage[kind, metric, device])))
    capacities = {'memory_mib': info.get('vram_gib'), 'used_gib': info.get('memory_gib'),
                  'kv_pct': 100, 'util_pct': 100}
    power = max((row['stats']['maximum'] for row in rows if row['metric'] == 'power_w'), default=0)
    return dict(rows=rows, points=[list(coords) for coords in sorted({coords for coords, index in observed})],
                rounds=len(observed), capacities=capacities, power_scale=max(1, ceil(power / 50) * 50))


def grids(points):
    for output in sorted({point['coords'][1] for point in points}):
        cells = {(inputs, concurrency): point for point in points
                 for inputs, length, concurrency in [point['coords']] if length == output}
        inputs = sorted({key[0] for key in cells})
        columns = sorted({key[1] for key in cells})
        if len(inputs) < 2 or len(columns) < 2:
            continue
        for metric in ('output', 'TTFT', 'decode', 'prefill'):
            values = [point['metrics'][metric] for point in cells.values() if metric in point['metrics']]
            if values:
                yield dict(output=output, inputs=inputs, columns=columns, cells=cells, metric=metric,
                           low=min(values), high=max(values))


def aggregate(data):
    validate_numbers(data)
    validator = Draft202012Validator(load(ROOT / 'matrix.schema.json'))
    error = next(validator.iter_errors(data), None)
    if error:
        raise ValueError(f'{error.json_path} 不符合性能基线规范（{error.validator}）')
    mtp_enabled = data['config'].get('mtp_enabled', False)
    points = []
    for point in sorted(data['points'], key=lambda item: (item['output_tokens'], item['input_tokens'], item['concurrency'])):
        points.append(dict(**summarize(point), gpu=gpu_observations(point), mtp=mtp_metrics(point['rounds'], mtp_enabled),
                           engine=engine_metrics(point['rounds'])))
    resources = resource_rows(data['points'])
    if resources and not data['config'].get('sample_interval_s'):
        raise ValueError('资源数据需提供采样间隔')
    config = {key: text(value, key) if isinstance(value, str) else value for key, value in data['config'].items()}
    info = {key: text(value, key) if isinstance(value, str) else value for key, value in data['info'].items()}
    if 'environment' in info:
        info['environment'] = {name: environment_lines({name: value}).split('=', 1)[1] if value is not None else None
                               for name, value in info['environment'].items()}
    return build_report(data, info, config, points, resource_summary(data['points'], info))


def build_report(data, info, config, points, usage):
    lookup = {point['coords']: point['metrics'] for point in points}
    if len(lookup) != len(points):
        raise ValueError('重复工况应放入同一 rounds 数组')
    groups = defaultdict(dict)
    for point in points:
        inputs, output, concurrency = point['coords']
        groups[inputs, output][concurrency] = point
    for series in groups.values():
        comparison = tradeoff(series)
        front = set(comparison['frontier']) if comparison else set()
        for level, point in series.items():
            point['pareto'] = bool(comparison and comparison['pairs'].get(level) in front)
    total = dict(points=len(points), complete=0, rounds=0, successful_rounds=0)
    for point in points:
        inputs, output, concurrency = point.pop('coords')
        point.update(input_tokens=inputs, output_tokens=output, concurrency=concurrency)
        runs = point.pop('rounds')
        point['round_count'] = len(runs)
        point['successful_rounds'] = sum(run['status'] == 'ok' for run in runs)
        total['rounds'] += len(runs)
        total['successful_rounds'] += point['successful_rounds']
        total['complete'] += not point['errors']
        base = lookup.get((inputs, output, 1), {}).get('output')
        if base and point['metrics']:
            point['metrics']['efficiency'] = point['metrics']['output'] / (base * concurrency) * 100
        point.pop('spans', None)
    return dict(suite=REPORT_VERSION, demo=data['demo'], service=text(data['service'], 'service'),
                scenario=text(data['scenario'], 'scenario'), date=date.fromisoformat(data['date']).isoformat(),
                info=info, config=config, totals=total, points=points, usage=usage)


def validate_report(data):
    validate_numbers(data)
    validator = Draft202012Validator(load(ROOT / 'matrix-report.schema.json'))
    error = next(validator.iter_errors(data), None)
    if error:
        raise ValueError(f'{error.json_path} 不符合统计报告规范（{error.validator}）')
    points = [dict(point, coords=(point['input_tokens'], point['output_tokens'], point['concurrency']))
              for point in data['points']]
    seen = set()
    for point in points:
        if point['coords'] in seen or point['successful_rounds'] > point['round_count']:
            raise ValueError('工况重复或轮次数不合法')
        seen.add(point['coords'])
        metrics = point['metrics']
        if (point['successful_rounds'] and not metrics.get('output')) or (not point['successful_rounds'] and metrics):
            raise ValueError('成功轮次和吞吐结果不一致')
    baselines = {point['coords'][:2] for point in points if point['concurrency'] == 1 and point['metrics']}
    for point in points:
        if point['metrics'] and point['coords'][:2] in baselines and 'efficiency' not in point['metrics']:
            raise ValueError('缺少吞吐扩展效率')
    config = data['config']
    if data['usage']['rows'] and not config.get('sample_interval_s'):
        raise ValueError('资源数据需提供采样间隔')
    return points


def prepare(data):
    if data.get('suite') == VERSION:
        data = aggregate(data)
    points = validate_report(data)
    config = data['config']
    facts = basic_info(dict(data, suite=VERSION))
    cache = {'cold':'冷缓存', 'warm':'热缓存', 'disabled':'关闭', 'unknown':'未采集'}
    facts['测试配置'] = [
        ('压测工具', f"{config['source']} · {config['version']}", 'source'),
        ('负载模式', '固定并发 · 闭环', 'mode'),
        ('数据集 / 随机种子', f"{config['dataset']} / {config.get('seed', '未采集')}", 'dataset'),
        ('预热请求数', config.get('warmup_requests', '未采集'), 'warmup_requests'),
        ('前缀缓存', cache[config['cache']], 'cache'),
        ('忽略 EOS', ('是' if config['ignore_eos'] else '否') if 'ignore_eos' in config else '未采集', 'ignore_eos'),
    ]
    return dict(demo=data['demo'], suite=VERSION, subject='性能基线测试', subject_en='Performance Baseline',
                service=text(data['service'], 'service'), scenario=text(data['scenario'], 'scenario'),
                date=date.fromisoformat(data['date']).isoformat(), facts=facts, config=config,
                usage=dict(data['usage'], curves=list(gpu_curves(points))), analysis=comparisons(points),
                latency_charts=list(latency_charts(points)), mtp_enabled=config.get('mtp_enabled', False),
                points=points, totals=data['totals'],
                concurrency=list(curves(points, 2)), context=list(curves(points, 0)), matrices=list(grids(points)),
                statuses=STATUS)


def render(data):
    return template_environment().get_template('matrix.html.j2').render(covers=cover('matrix'), **prepare(data))
