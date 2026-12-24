import math
from array import array
from statistics import mean

import ijson

from ..core.results import ErrorType, failure

LATENCIES = {'latency': 'request_latency', 'ttft': 'time_to_first_token', 'tpot': 'time_per_output_token'}


def _entries(path):
    try:
        with path.open('rb') as stream:
            yield from ijson.items(stream, 'item', use_float=True)
    except ijson.JSONError as exc:
        raise ValueError('invalid soak lifecycle JSON') from exc


def split_windows(path, options, metrics):
    duration = options.get('seconds',60)
    width = options.get('window_seconds',30)
    rate = options.get('rate',1)
    origin = min(entry['scheduled_time'] for entry in _entries(path))
    minimum = options.get('min_load', .95)
    rows = [dict(start_s=start, seconds=min(width, duration-start), planned=0, requests=0,
                 successes=0, failures=0, requested_rate=rate, tokens=0,
                 samples={key: array('d') for key in LATENCIES}) for start in range(0, duration, width)]
    for entry in _entries(path):
        elapsed = entry['start_time'] - origin
        scheduled = entry['scheduled_time'] - origin
        if not 0 <= elapsed < duration or not 0 <= scheduled < duration:
            raise ValueError('invalid request timestamp')
        rows[int(scheduled // width)]['planned'] += 1
        row = rows[int(elapsed // width)]
        row['requests'] += 1
        if entry['error'] is not None:
            row['failures'] += 1
            continue
        row['successes'] += 1
        computed = entry['computed_metrics']
        row['tokens'] += computed['output_tokens']
        for key, source in LATENCIES.items():
            value = computed.get(source)
            if value is not None:
                if not math.isfinite(value) or value < 0:
                    raise ValueError('invalid soak latency')
                row['samples'][key].append(value)
    for key in ('requests', 'successes'):
        if key in metrics and sum(row[key] for row in rows) != metrics[key]:
            raise ValueError('soak request count mismatch')
    for row in rows:
        row['achieved_rate'] = row['requests'] / row['seconds']
        row['requests_per_sec'] = row['successes'] / row['seconds']
        row['output_tokens_per_sec'] = row.pop('tokens') / row['seconds']
        for key, samples in row.pop('samples').items():
            values = sorted(samples)
            if values:
                row[key] = mean(values)
                row[key+'_p99'] = values[math.ceil(.99*len(values))-1]
        if not row['requests'] or not row['planned'] or row['requests'] < row['planned'] * minimum:
            row['status'] = 'invalid'
        else:
            row['success_per_scheduled'] = row['successes'] / row['planned']
            passed = row['successes'] and row['failures']/row['requests'] <= options.get('max_error_rate',.01)
            row['status'] = 'pass' if passed else 'fail'
    return rows


def evaluate(options, summary, failed):
    if failed:
        return failed
    records = summary["cases"]
    throughput = 'requests_per_sec'
    if options.get('continuous'):
        rows = records[0]['metrics']['windows']
        planned = math.floor(options.get('seconds', 60) * options.get('rate', 1))
        if sum(row['requests'] for row in rows) < planned * options.get('min_load', .95):
            return failure(ErrorType.VALIDATION, 'insufficient total soak load')
        if any(row['status'] == 'invalid' for row in rows):
            return failure(ErrorType.VALIDATION,'incomplete soak load window')
        if any(row['status'] != 'pass' for row in rows):
            return failure(ErrorType.THRESHOLD,'soak window failed')
        records = [{'metrics':row} for row in rows]
        throughput = 'success_per_scheduled'
    drift = {}
    for key in (throughput, 'latency', 'ttft', 'tpot'):
        baseline = records[0]["metrics"].get(key)
        if baseline:
            if any(key not in record['metrics'] for record in records):
                return failure(ErrorType.VALIDATION, 'missing soak metric: '+key)
            drift[key] = max(abs(record["metrics"][key] / baseline - 1) for record in records)
    summary["max_relative_drift"] = drift
    if any(change > options.get("max_drift", 1) for change in drift.values()):
        return failure(ErrorType.THRESHOLD, "soak drift exceeds threshold")
    return None
