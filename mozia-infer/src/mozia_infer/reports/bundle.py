import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..artifacts import write_json
from . import acceptance, matrix
from .common import load, unique_fields


def write_report(directory, report):
    html = matrix.render(report)
    write_json(directory / 'report.json', report)
    (directory / 'report.html').write_text(html, encoding='utf-8')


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


def generate(source: Path, output: Path):
    try:
        if source.is_dir() and (source / 'inference-perf.json').exists():
            from .native_matrix import from_native
            data = from_native(source)
        else:
            data = read_raw(source) if source.is_dir() else load(source)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError('原始数据目录格式不正确') from exc
    suite = data.get('suite') if isinstance(data, dict) else None
    if output.suffix.lower() == '.html':
        if output.resolve() == source.resolve():
            raise ValueError('输出应为独立的 .html 文件')
        renderer = matrix if suite in (matrix.VERSION, matrix.REPORT_VERSION) else acceptance
        output.write_text(renderer.render(data), encoding='utf-8')
        return
    if output.suffix.lower() == '.json':
        if output.resolve() == source.resolve() or suite not in (matrix.VERSION, matrix.REPORT_VERSION):
            raise ValueError('统计输出应为独立的矩阵 JSON 文件')
        report = matrix.aggregate(data) if suite == matrix.VERSION else data
        matrix.validate_report(report)
        write_json(output, report)
        return
    if output.suffix or output.exists() or suite != matrix.VERSION:
        raise ValueError('请选择新的矩阵产物目录或指定 .html 文件')
    report = matrix.aggregate(data)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp) / 'result'
        staging.mkdir()
        export_raw(staging / 'raw', data)
        write_report(staging, report)
        staging.rename(output)
