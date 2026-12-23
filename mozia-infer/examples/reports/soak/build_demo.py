"""Build the synthetic 24-hour layout proof. No service is contacted."""

import json
from pathlib import Path
from statistics import mean

from mozia_infer.reports.common import basic_info, load, template_environment
from mozia_infer.reports.covers import cover


ROOT = Path(__file__).resolve().parent
HOURS = 24
RATE = 4
SAMPLE_SECONDS = 10
MIX = [(1024, 128, 50), (4096, 256, 30), (8192, 512, 20)]
LIMITS = dict(duration=HOURS, load=99, coverage=99, success=99.9, interruptions=0, restarts=0,
              ttft=2000, tpot=35, loss=5, ram_growth=5, vram_growth=2, throttle=0)


def synthetic_windows():
    pressure = [0, 2, 3, 1, 4, 2, 0, 2, 5, 2, 3, 1, 2, 3, 6, 19, 4, 2, 1, 3, 4, 2, 1, 2]
    for hour, level in enumerate(pressure):
        timeout = {4: 1, 15: 9, 16: 1, 20: 1}.get(hour, 0)
        server_error = {8: 1, 15: 3}.get(hour, 0)
        sent = RATE * 3600
        tokens = sum(sent * share // 100 * output for _, output, share in MIX)
        yield dict(hour=hour, sent=sent, active_s=3600, samples=3600 // SAMPLE_SECONDS,
                   timeout=timeout, server_error=server_error, interrupted_s=0, restarts=0,
                   output_tokens=tokens - (timeout + server_error) * 512,
                   ttft=860 + 80 * level + (40 if hour == 15 else 0), tpot=23 + .5 * level,
                   e2e=10980 + 235 * level, itl=39 + level, queue=2 + 2 * level,
                   gpu=74 + level, vram=round(70 + level * .16 + hour * .012, 2),
                   ram=round(124 + .15 * hour + .38 * level, 2), cpu=23 + level,
                   temperature=65 + level, power=296 + 5 * level, throttle_s=0,
                   kv=52 + 2 * level, preemptions=2 if hour == 15 else 0)


def summarize(windows):
    rows = []
    for record in windows:
        failed = record['timeout'] + record['server_error']
        rows.append(dict(record, failed=failed, slot=f"{record['hour']:02}:00",
                         success=100 * (1 - failed / record['sent']) if record['sent'] else None,
                         output=record['output_tokens'] / 3600,
                         load=100 * record['sent'] / (3600 * RATE)))

    def total(key):
        return sum(row[key] for row in rows)

    first, last = rows[0], rows[-1]
    worst = max(rows, key=lambda row: row['ttft'])
    active = total('active_s') / 3600
    coverage = total('samples') * SAMPLE_SECONDS / (HOURS * 36)
    success = 100 * (1 - total('failed') / total('sent')) if total('sent') else None
    change = {key: 100 * (last[key] / first[key] - 1) if first[key] else None
              for key in ('output', 'ttft', 'tpot', 'itl', 'e2e', 'ram', 'vram')}
    checks = []

    def check(key, actual, direction='≤', category='quality'):
        limit = LIMITS[key]
        passed = actual is not None and {'≤': actual <= limit, '≥': actual >= limit, '=': actual == limit}[direction]
        status = 'pass' if passed else 'missing' if actual is None else category
        checks.append(dict(key=key, actual=actual, limit=limit, direction=direction, status=status))

    check('load', min(row['load'] for row in rows), '≥', 'invalid')
    check('duration', active, '=', 'invalid')
    check('coverage', coverage, '≥', 'missing')
    check('success', success, '≥')
    check('interruptions', total('interrupted_s'))
    check('restarts', total('restarts'))
    check('ttft', worst['ttft'])
    check('tpot', max(row['tpot'] for row in rows))
    check('loss', max(0, -change['output']) if change['output'] is not None else None)
    check('ram_growth', max(0, change['ram']))
    check('vram_growth', max(0, change['vram']))
    check('throttle', total('throttle_s'))
    statuses = {item['status'] for item in checks}
    if [row['hour'] for row in rows] != list(range(HOURS)):
        statuses.add('invalid')
    verdict = next(state for state in ('invalid', 'missing', 'quality', 'pass') if state in statuses)
    for row in rows:
        row['over'] = row['ttft'] > LIMITS['ttft'] or row['tpot'] > LIMITS['tpot']
    return dict(hours=rows, active=active, coverage=coverage, requests=total('sent'),
                samples=total('samples'), expected=HOURS * 3600 // SAMPLE_SECONDS,
                success=success, successful=total('sent')-total('failed'), errors=total('server_error'),
                timeout=total('timeout'), restarts=total('restarts'), downtime=total('interrupted_s'),
                change=change, worst=worst['hour'], checks=checks, verdict=verdict,
                over=[row['slot'] for row in rows if row['over']],
                events=[row['hour'] for row in rows if row['failed'] or row['over'] or row['preemptions']],
                resources={name: dict(peak=max(row[name] for row in rows),
                                      average=mean(row[name] for row in rows))
                           for name in ('gpu', 'cpu', 'vram', 'ram', 'kv', 'temperature', 'power')})


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def main():
    raw = ROOT / 'raw'
    raw.mkdir(exist_ok=True)
    save(raw / 'demo-hourly.json', list(synthetic_windows()))
    source = load(ROOT.parent / 'matrix' / 'report.json')
    info = dict(source['info'], period='2026-12-22 00:00 – 2026-12-23 00:00 UTC+8')
    report = dict(suite='soak-demo-1.0.0', demo=True, date='2026-12-23', info=info,
                  service=source['service'], scenario='24 小时持续负载',
                  config=dict(hours=HOURS, rate=RATE, sample_s=SAMPLE_SECONDS, mix=MIX,
                              warmup_min=15, timeout_s=30, seed=42, thresholds=LIMITS),
                  **summarize(load(raw / 'demo-hourly.json')))
    save(ROOT / 'report.json', report)
    data = load(ROOT / 'report.json')
    html = template_environment().get_template('soak.html.j2').render(
        covers=cover('soak'), subject='长稳测试', facts=basic_info(data), **data)
    (ROOT / 'report.html').write_text(html, encoding='utf-8')


if __name__ == '__main__':
    main()
