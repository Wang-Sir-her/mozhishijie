from datetime import date

from ..infrastructure.artifacts import write_json
from ..core.evidence import load, text
from .matrix import build_report, resource_summary, summarize


def _request(values):
    tokens = values.get('tpot_output_tokens') or values['output_tokens']
    request = dict(input_tokens=values['input_tokens'], output_tokens=tokens)
    for key, name in [('request_latency', 'e2e_ms'), ('time_to_first_token', 'ttft_ms')]:
        if values.get(key) is not None:
            request[name] = values[key] * 1000
    if tokens > 1 and values.get('time_per_output_token') is not None:
        request['decode_ms'] = values['time_per_output_token'] * (tokens - 1) * 1000
    if values.get('inter_token_latencies'):
        request['itl_ms'] = [value * 1000 for value in values['inter_token_latencies']]
    return request


def _point(folder, prefix, params, record):
    metrics = record.get('metrics', {})
    status = 'not_run'
    if record:
        status = 'timeout' if record['status'] == 'timeout' else 'request_error'
    if metrics.get('successes'):
        status = 'ok' if metrics['successes'] == metrics['requests'] else 'partial'
    point = dict(coords=(params['input_tokens'], params['output_tokens'], params['concurrency']),
                 rounds=[dict(status=status)], errors=[] if status == 'ok' else [status],
                 metrics={}, latency={}, decode_count=0, gpu=dict(util=None, memory=None), engine={}, mtp=None)
    if status != 'ok':
        return point
    path = folder / f'{prefix}per_request_lifecycle_metrics.json'
    if path.is_file():
        entries = load(path)
        if entries and all(entry.get('computed_metrics') for entry in entries):
            requests = [_request(entry['computed_metrics']) for entry in entries]
            run = dict(status='ok', requests=metrics['requests'], duration_s=metrics['seconds'], successful=requests)
            point.update(summarize(dict(**params, rounds=[run])))
            return point
    summary = load(folder / f'{prefix}summary_lifecycle_metrics.json')
    rates = summary['successes']['throughput']
    for key, name in [('input_tokens_per_sec', 'input'), ('output_tokens_per_sec', 'output'),
                      ('total_tokens_per_sec', 'total'), ('requests_per_sec', 'rps')]:
        if key in rates:
            point['metrics'][name] = rates[key]
    for key, name in [('latency_p95', 'E2E'), ('ttft_p95', 'TTFT'), ('tpot_p95', 'TPOT'), ('itl_p95', 'ITL')]:
        if key in metrics:
            point['metrics'][name] = metrics[key] * 1000
    return point


def from_native(raw, index=None):
    if index is None:
        index = load(raw / 'inference-perf.json')
    prefix = index['prefix']
    if not isinstance(prefix, str) or any(char in prefix for char in '/\\:'):
        raise ValueError('引擎报告前缀无效')
    points = [_point(raw / f'case-{number:04d}', prefix, row['params'], row['result'])
              for number, row in enumerate(index['cases'], 1)]
    points.sort(key=lambda point: (point['coords'][1], point['coords'][0], point['coords'][2]))
    info = index['info']
    return build_report(index['metadata'], info, index['config'], points, resource_summary([], info))
