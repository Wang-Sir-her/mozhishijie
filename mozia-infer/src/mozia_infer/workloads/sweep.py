"""Select only measured levels from a native Inference Perf sweep."""
import math
from ..analysis.capacity import classify
import time

from ..infrastructure.artifacts import write_json
from ..core.models import ConfigError
from ..core.checks import fraction, integer, keys, mapping, positive
from ..core.results import ErrorType, failure

SWEEP_OPTIONS = frozenset({'verify_seconds','min_requests','min_load','overload','target_rps'})


def validate_sweep(options, perf):
    keys(options, SWEEP_OPTIONS | {'max_error_rate','slo','min_attainment'}, 'capacity')
    load = perf['load']
    if load.get('type', 'constant') not in ('constant','poisson') or 'trace' in load:
        raise ConfigError('sweep requires constant or poisson')
    sweep = mapping(load['sweep'], 'sweep')
    if sweep.get('type') not in ('linear','geometric'):
        raise ConfigError('sweep.type must be linear or geometric')
    integer(sweep.get('num_stages', 5), 'num_stages', 2)
    integer(sweep.get('stage_duration', 180), 'stage_duration', 1)
    integer(sweep.get('num_requests'), 'sweep.num_requests', 2)
    positive(sweep.get('timeout',60), 'sweep.timeout')
    report = perf.get('report', {})
    if report.get('request_lifecycle', {}).get('per_stage', True) is not True:
        raise ConfigError('sweep requires per_stage')
    if 'goodput' in report and 'slo' in options:
        raise ConfigError('choose native goodput or options.slo')
    native = mapping(report.get('goodput', {}), 'goodput')
    slo = mapping(native.get('constraints', options.get('slo', {})), 'slo')
    if not slo:
        raise ConfigError('explicit SLO required for sweep')
    keys(slo, {'ttft','tpot','itl','ntpot','request_latency'}, 'slo')
    for metric, limit in slo.items():
        positive(limit, metric)
    for key in ('min_load','min_attainment'):
        fraction(options.get(key, .99), key)
        positive(options.get(key, .99), key)
    integer(options.get('verify_seconds',600), 'verify_seconds', 1)
    integer(options.get('min_requests',100), 'min_requests', 2)
    if 'target_rps' in options:
        positive(options['target_rps'], 'target_rps')
    if 'overload' in options:
        stress = mapping(options['overload'], 'overload')
        keys(stress, {'rate','max_rate','seconds','window_seconds','windows'}, 'overload')
        if positive(stress.get('rate'), 'rate') > positive(stress.get('max_rate'), 'max_rate'):
            raise ConfigError('overload exceeds max_rate')
        integer(stress.get('seconds'), 'seconds', 1)
        integer(stress.get('window_seconds'), 'window_seconds', 1)
        integer(stress.get('windows', 2), 'windows', 2)
        if stress.get('windows', 2) > 100:
            raise ConfigError('too many recovery windows')


def execute_sweep(config, directory, cwd, run_case, cleanup=None):
    test = config.tests['capacity']
    options = test.options
    sweep = test.inference_perf['load']['sweep']
    limits = dict(success=1-options.get('max_error_rate', .01), attainment=options.get('min_attainment', .99),
                  load=options.get('min_load', .95))
    records = []
    summary = dict(cases=records, thresholds=limits, candidate_rps=None, capacity_rps=None,
                   overload='not_run', recovery='not_run')
    deadline = time.monotonic() + config.execution.timeout_seconds

    def run(phase, stages=None):
        folder = directory/'raw'/f'{phase}-{len(records):04d}'
        folder.mkdir(mode=0o700, parents=True)
        remaining = deadline-time.monotonic()
        plan = {'load':{'stages':stages, 'interval':0}} if stages else {}
        record = (run_case(config, 'capacity', folder, cwd, plan, remaining) if remaining > 0 else
                  failure(ErrorType.TIMEOUT, 'capacity deadline exceeded'))
        record.update(parameters={'phase':phase}, folder=str(folder.relative_to(directory)))
        records.append(record)
        if 'metrics' not in record:
            return []
        rows = record['metrics']['stages']
        expected = len(stages) if stages else sweep.get('num_stages', 5)
        if len(rows) != expected:
            record.update(failure(ErrorType.VALIDATION, 'missing or extra capacity stages'))
            return []
        for index, row in enumerate(rows):
            spec = stages[index] if stages else {}
            duration = spec.get('duration', sweep.get('stage_duration',180))
            row['status'] = classify(row, limits, duration, options.get('min_requests',100) if phase=='verify' else 2)
            if stages and not math.isclose(row.get('requested_rate',0), spec['rate']):
                row['status'] = 'invalid'
        return rows

    def finish(error=None):
        last = records[-1]
        if 'metrics' not in last or last.get('category') == ErrorType.VALIDATION:
            error = {key:last[key] for key in ('status','category','error')}
        summary.update(planned=len(records), **(error or {'status':'passed'}))
        for record in records:
            write_json(directory/record['folder']/'case-result.json', record)
        write_json(directory/'performance-summary.json', summary)
        return {key:last[key] for key in ('command','return_code','stdout_file','stderr_file') if key in last} | (
            error or {'status':'passed'})

    rows = run('sweep')
    candidates = sorted({row['requested_rate'] for row in rows if row['status']=='pass'}, reverse=True)
    if not candidates:
        return finish(failure(ErrorType.THRESHOLD, 'no qualified sweep stage'))
    summary['candidate_rps'] = candidates[0]
    for rate in candidates:
        verified = run('verify', [dict(rate=rate, duration=options.get('verify_seconds',600))])
        if not verified:
            return finish()
        if verified[0]['status'] == 'pass':
            summary['capacity_rps'] = rate
            break
    else:
        return finish(failure(ErrorType.THRESHOLD, 'no verified capacity'))
    if rate < options.get('target_rps',0):
        return finish(failure(ErrorType.THRESHOLD, 'capacity below target'))
    stress = options.get('overload')
    if stress:
        if stress['rate'] <= rate:
            return finish(failure(ErrorType.CONFIG, 'overload rate must exceed verified capacity'))
        stages = [dict(rate=stress['rate'], duration=stress['seconds'])]
        stages.extend(dict(rate=rate, duration=stress['window_seconds']) for _ in range(stress.get('windows',2)))
        rows = run('overload', stages)
        if not rows:
            return finish()
        summary['overload'] = 'observed' if rows[0]['status'] in ('pass','fail') else 'invalid'
        rows[0]['status'] = summary['overload']
        summary['recovery'] = 'pass' if all(row['status']=='pass' for row in rows[1:]) else 'fail'
        if summary['recovery'] != 'pass' or summary['overload'] == 'invalid':
            return finish(failure(ErrorType.THRESHOLD, 'overload or sustained recovery not verified'))
    return finish()
