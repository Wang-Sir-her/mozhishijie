import json
from ..core.evidence import load, unique_fields
from ..infrastructure.artifacts import write_json
from . import matrix
from .native_matrix import from_native
from .runtime import analyze


def export_raw(directory, data):
    directory.mkdir(mode=0o700)
    records = []
    with (directory / 'requests.jsonl').open('w', encoding='utf-8') as requests, \
            (directory / 'monitor.jsonl').open('w', encoding='utf-8') as monitor:
        for point in data['points']:
            coords = {key: point[key] for key in ('input_tokens', 'output_tokens', 'concurrency')}
            rounds = []
            for index, run in enumerate(point['rounds'], 1):
                summary = run.copy()
                for key, stream in [('successful', requests), ('resources', monitor)]:
                    for item in summary.pop(key, []):
                        record = dict(**coords, round=index, data=item)
                        stream.write(json.dumps(record, ensure_ascii=False) + '\n')
                rounds.append(summary)
            records.append(dict(**coords, rounds=rounds))
    write_json(directory / 'benchmark.json', dict(data, points=records))


def read_raw(directory):
    data = load(directory / 'benchmark.json')
    rounds = {}
    for point in data['points']:
        for index, run in enumerate(point['rounds'], 1):
            rounds[point['input_tokens'], point['output_tokens'], point['concurrency'], index] = run
    for filename, key in [('requests.jsonl', 'successful'), ('monitor.jsonl', 'resources')]:
        with (directory / filename).open(encoding='utf-8') as stream:
            for index, line in enumerate(stream, 1):
                row = json.loads(line, object_pairs_hook=unique_fields)
                try:
                    coords = tuple(row.pop(name) for name in ('input_tokens', 'output_tokens', 'concurrency', 'round'))
                    rounds[coords].setdefault(key, []).append(row['data'])
                except (TypeError, KeyError, AttributeError) as exc:
                    raise ValueError(f'{filename}:{index} 无效的轮次或记录') from exc
    return data


def compute(source):
    try:
        if source.is_dir():
            if (source / 'run.json').exists():
                return analyze(source)
            if (source / 'inference-perf.json').exists():
                return from_native(source)
            data = read_raw(source)
        else:
            data = load(source)
        if data.get('suite') == matrix.VERSION:
            return matrix.aggregate(data)
        if data.get('suite') == matrix.REPORT_VERSION:
            matrix.validate_report(data)
            return data
        raise ValueError('expected a task raw directory or matrix dataset')
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError('invalid raw data') from exc
