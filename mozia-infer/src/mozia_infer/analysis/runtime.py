from datetime import datetime, timezone
from statistics import mean

from ..core.evidence import load, text
from ..infrastructure.artifacts import write_json
from .accuracy import calculate
from .metrics import validate_reports
from .soak import split_windows, evaluate
from .native_matrix import from_native

VERSION = 'runtime-1.0.0'
LABELS = {
    'accept': ('部署能力验收', 'Acceptance'), 'accuracy': ('任务精度回归', 'Accuracy'),
    'capacity': ('容量与压力测试', 'Capacity & Stress'), 'stress': ('容量与压力测试', 'Capacity & Stress'),
    'matrix': ('性能基线测试', 'Performance Baseline'), 'soak': ('长稳测试', 'Soak'),
    'replay': ('流量回放测试', 'Traffic Replay'),
}


SCENARIOS = {name: title for name, (title, english) in LABELS.items()}


def capture(context, details, started, finished, resources):
    directory, name, config = context.directory, context.name, context.config
    raw = directory / 'raw'
    raw.mkdir(mode=0o700, exist_ok=True)
    target = config.target
    options = config.tests[name].options
    evidence = dict(schema='mozia.raw/1', kind=name, start=started, end=finished,
                    service=text(target.model or target.server_type, 'model'),
                    mock=target.server_type == 'mock', options=options,
                    info=dict(model=target.model or None, adapter=target.server_type, context=target.context_length),
                    result={key: details[key] for key in ('status', 'category') if key in details},
                    expected={label: row['expected'] for label, row in resources.items()})
    path = directory / 'performance-summary.json'
    if path.exists():
        summary = load(path)
        cases = []
        for index, record in enumerate(summary['cases'], 1):
            folder = record['folder']
            location = folder[4:] if folder.startswith('raw/') else f'case-{index:04d}'
            cases.append(dict(folder=location, parameters=record['parameters'], status=record['status'],
                              measured='metrics' in record,
                              decisions=[stage.get('status') for stage in record.get('metrics', {}).get('stages', [])]))
        evidence['performance'] = {key:value for key,value in summary.items()
                                   if key not in ('cases','error','max_relative_drift')}
        evidence['performance']['cases'] = cases
        if name == 'matrix' and 'native' not in cases[0]['parameters']:
            missing = any(row.get('metrics', {}).get('output_tokens_per_sec') == 0 for row in summary['cases'])
            evidence['matrix'] = not (evidence['mock'] and missing)
    write_json(raw/'run.json', evidence)
    return raw


def monitoring(raw, evidence):
    if not evidence['expected']:
        return {}
    series = load(raw/'prometheus.json')['series']
    rows = {}
    for label, expected in evidence['expected'].items():
        values = [value for stamp, value in series[label]]
        rows[label] = dict(count=len(values), expected=expected, mean=mean(values) if values else None,
                           peak=max(values, default=None), complete=len(values) == expected)
    return rows


def recompute(raw, evidence):
    summary = evidence['performance']
    options = evidence['options']
    name = evidence['kind']
    for case in summary['cases']:
        if not case['measured']:
            continue
        folder = (raw / case['folder']).resolve()
        if folder.parent != raw.resolve():
            raise ValueError('invalid raw case directory')
        settings = load(folder/'settings.json')
        prefix = settings['storage']['local_storage'].get('report_file_prefix') or ''
        if any(char in prefix for char in '/\\:'):
            raise ValueError('invalid engine report prefix')
        metrics = validate_reports(folder, settings, name == 'capacity')
        case['metrics'] = metrics
        case['prefix'] = prefix
        for stage, status in zip(metrics['stages'], case['decisions'], strict=True):
            if status:
                stage['status'] = status
        if name == 'soak' and options.get('continuous'):
            metrics['windows'] = split_windows(folder / f'{prefix}per_request_lifecycle_metrics.json', options, metrics)
    if name == 'soak' and all(case['measured'] for case in summary['cases']):
        verdict = evaluate(options, summary, None)
        if verdict:
            summary.update(verdict)
    return summary


def native_matrix(raw, evidence, summary, resources):
    info = {key:value for key,value in evidence['info'].items() if value is not None}
    cases = summary['cases']
    entries = [dict(params=params, result=cases[index] if index < len(cases) else {})
               for index, params in enumerate(summary['parameters'])]
    metadata = dict(service=evidence['service'][:20], scenario='性能基线', demo=evidence['mock'],
                    date=datetime.fromtimestamp(evidence['end'], timezone.utc).date().isoformat())
    settings = dict(source='Inference Perf', version='未采集', mode='closed_loop',
                    dataset='mock' if evidence['mock'] else 'random', cache='unknown')
    index = dict(metadata=metadata, info=info, config=settings, cases=entries,
                 prefix=next((case['prefix'] for case in cases if case['measured']), ''))
    report = from_native(raw, index)
    report.update(monitoring=resources, run_status=evidence['result']['status'])
    return report


def analyze(raw):
    evidence = load(raw / 'run.json')
    if evidence.get('schema') != 'mozia.raw/1':
        raise ValueError('unsupported raw schema')
    name = evidence['kind']
    service = evidence['service']
    details = evidence['result']
    if details['status'] == 'passed':
        if name == 'accept' and not (raw / 'checks.json').is_file():
            raise ValueError('missing acceptance evidence')
        if name == 'accuracy' and not (raw / 'evaluation.json').is_file():
            raise ValueError('missing evaluation evidence')
        if name not in ('accept', 'accuracy') and not evidence.get('performance', {}).get('cases'):
            raise ValueError('missing performance evidence')
    begin, finish = [datetime.fromtimestamp(evidence[key], timezone.utc) for key in ('start', 'end')]
    info = evidence['info']
    info['period'] = f'{begin:%Y-%m-%d %H:%M:%S} – {finish:%Y-%m-%d %H:%M:%S} UTC'
    resources = monitoring(raw, evidence)
    data = dict(suite=VERSION, kind=name, date=finish.date().isoformat(), service=service,
                demo=evidence['mock'], scenario=SCENARIOS.get(name, name), info=info,
                status=details['status'], category=details.get('category'), resources=resources,
                checks=[], scores={}, points=[], controls={})
    if name == 'accept' and (raw / 'checks.json').exists():
        report = load(raw / 'checks.json')
        if report['model']:
            info['model'] = data['service'] = report['model']
        data['checks'] = [{key: row[key] for key in ('name', 'status', 'latency_ms')}
                          for row in report['checks']]
        if not data['checks'] or any(row['status'] != 'pass' for row in data['checks']):
            data.update(status='failed', category='acceptance')
    elif name == 'accuracy' and (raw / 'evaluation.json').exists():
        evaluation = load(raw / 'evaluation.json')
        scores = calculate(raw, evaluation['names'], evaluation['baseline'], evaluation['options'])
        data.update(protocol=evaluation['protocol'], scores=scores)
        if any(row['passed'] is False for row in scores.values()):
            data.update(status='failed', category='threshold')
    elif evidence.get('performance'):
        summary = recompute(raw, evidence)
        if summary.get('status') == 'failed' and data['status'] == 'passed':
            data.update(status='failed', category=summary.get('category'))
        if name == 'matrix' and evidence.get('matrix'):
            return native_matrix(raw, evidence, summary, resources)
        data['controls'] = {key: summary[key] for key in (
            'capacity_rps', 'candidate_rps', 'recovery', 'overload', 'max_qualified',
            'max_relative_drift', 'recovered', 'thresholds') if key in summary}
        if name == 'soak' and evidence['options'].get('continuous'):
            options = evidence['options']
            data['controls']['limits'] = dict(min_load=options.get('min_load', .95),
                max_error_rate=options.get('max_error_rate', .01), max_drift=options.get('max_drift', 1))
        for record in summary['cases']:
            metrics = record.get('metrics', {})
            for index, point in enumerate(metrics.get('windows') or metrics.get('stages') or [metrics]):
                params = record['parameters'].copy()
                if params.get('phase') == 'overload' and index:
                    params['phase'] = 'recovery'
                data['points'].append(dict(parameters=params, status=point.get('status', record['status']),
                                           metrics={key:value for key,value in point.items() if key != 'stages'}))
    return data
