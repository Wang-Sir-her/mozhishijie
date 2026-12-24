from collections import defaultdict

from ..core.evidence import text


def mtp_metrics(rounds, enabled):
    counters = []
    for run in rounds:
        if 'mtp' not in run:
            continue
        if not enabled:
            raise ValueError('提供 MTP 计数时须设置 mtp_enabled=true')
        counts = run['mtp']
        drafts, steps = counts['draft_tokens'], counts['verification_steps']
        if counts['accepted_tokens'] > drafts or steps > drafts or (drafts and not steps):
            raise ValueError('MTP 接受数、草稿数与验证次数不一致')
        if run['status'] == 'ok':
            counters.append(counts)
    if not counters or len(counters) != sum(run['status'] == 'ok' for run in rounds):
        return None
    drafts = sum(item['draft_tokens'] for item in counters)
    if not drafts:
        return None
    steps = sum(item['verification_steps'] for item in counters)
    accepted = sum(item['accepted_tokens'] for item in counters)
    return dict(drafts=drafts, accepted=accepted, steps=steps, rate=100 * accepted / drafts,
                length=accepted / steps)


def engine_metrics(rounds):
    devices = defaultdict(list)
    for run in rounds:
        if run['status'] == 'ok':
            for resource in run.get('resources', []):
                if resource['kind'] == 'engine':
                    devices[text(resource['device'], 'device')].append(resource['metrics'])
    result = {}
    for device, samples in devices.items():
        observed = {}
        for metric in ('kv_pct', 'waiting'):
            peaks = [max(row[metric]) for row in samples if metric in row]
            if peaks:
                observed[metric] = max(peaks)
        if all('preemptions' in row for row in samples) and len(samples) == sum(run['status'] == 'ok' for run in rounds):
            observed['preemptions'] = sum(row['preemptions'] for row in samples)
        if observed:
            result[device] = observed
    return result


def tradeoff(series):
    pairs = {level: (point['metrics']['decode'], point['metrics']['output'])
             for level, point in series.items() if 'decode' in point['metrics']}
    if len(pairs) < 2:
        return None
    frontier = []
    for pair in sorted(set(pairs.values()), reverse=True):
        if not frontier or pair[1] > frontier[-1][1]:
            frontier.append(pair)
    return dict(pairs=pairs, frontier=frontier, peak=frontier[-1][1])


def comparisons(points):
    groups = defaultdict(dict)
    levels = defaultdict(set)
    for point in points:
        inputs, output, level = point['coords']
        groups[output, inputs][level] = point
        levels[output].add(level)
    scaling, frontier, engine, mtp = [], [], [], []
    for (output, inputs), series in sorted(groups.items()):
        labels = sorted(levels[output])
        scope = dict(inputs=inputs, output=output, labels=labels, axis=2)
        base = series.get(1, {}).get('metrics', {}).get('output')
        actual = [series.get(level, {}).get('metrics', {}).get('output') for level in labels]
        if base and sum(value is not None for value in actual) >= 2:
            ideal = [base * level for level in labels]
            chart = dict(title='输出吞吐', unit='token/s', ceiling=max(ideal + [value for value in actual if value]),
                         lines={'实测': actual, '理想': ideal})
            scaling.append(dict(**scope, chart=chart, efficiency=[
                (level, point['metrics']['efficiency']) for level, point in series.items()
                if level != 1 and 'efficiency' in point['metrics']]))
        pairs = {level: (point['metrics']['decode'], point['metrics']['output'])
                 for level, point in series.items() if 'decode' in point['metrics']}
        if len(pairs) >= 2:
            frontier.append(dict(**scope, pairs=pairs, peak=max(pair[1] for pair in pairs.values()),
                                 frontier={pair for level, pair in pairs.items() if series[level]['pareto']}))
        devices = sorted({device for point in series.values() for device in point['engine']})
        for device in devices:
            rows = [series.get(level, {}).get('engine', {}).get(device, {}) for level in labels]
            engine.append(dict(**scope, device=device, rows=rows))
        if any(point['mtp'] for point in series.values()):
            mtp.append(dict(**scope, rows=[series.get(level, {}).get('mtp') or {} for level in labels]))
    return dict(scaling=scaling, frontier=frontier, engine=engine, mtp=mtp)


def latency_charts(points):
    for key, title in [('TTFT', '首字延迟'), ('TPOT', '每 token 生成时间'),
                       ('ITL', '相邻 token 间隔'), ('E2E', '端到端延迟')]:
        rows = [(point['coords'], point['latency'][key]) for point in points if key in point['latency']]
        if rows:
            peak = max(stats['p95'] for coords, stats in rows) or 1
            for start in range(0, len(rows), 12):
                yield dict(key=key, title=title, rows=rows[start:start+12], peak=peak)
