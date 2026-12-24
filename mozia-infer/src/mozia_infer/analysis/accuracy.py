from ..core.checks import fraction
import hashlib
import json
import math

def read_score(raw, name):
    paths = list((raw / 'reports').glob(f'*/{name}.json'))
    if len(paths) != 1:
        raise ValueError(f'{name}: missing or ambiguous EvalScope report')
    report = json.loads(paths[0].read_text(encoding='utf-8'))
    counts = report['execution_summary']
    if (report['schema_version'] != 2 or report['dataset_name'] != name or
            counts['incomplete'] is not False or counts['errored'] != 0 or
            counts['succeeded'] != counts['requested'] or counts['succeeded'] <= 0):
        raise ValueError(f'{name}: incomplete evaluation')
    identity = report['primary_metric_identity']
    primary, = [metric for metric in report['metrics'] if metric['identity'] == identity]
    score = primary['score']
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError(f'{name}: invalid score')
    digest = hashlib.sha256()
    samples = []
    for path in sorted((raw / 'reviews' / paths[0].parent.name).glob(f'{name}_*.jsonl')):
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                review = json.loads(line)
                inputs = [msg['content'] for msg in review['messages'] if msg['role'] in ('user', 'system')]
                if not inputs:
                    raise ValueError(f'{name}: missing question')
                samples.append(json.dumps([path.name, inputs, review['target']], sort_keys=True))
    if len(samples) != counts['requested']:
        raise ValueError(f'{name}: missing reviews')
    digest.update(json.dumps(sorted(samples)).encode())
    return dict(metric=identity, score=score, samples=len(samples), fingerprint=digest.hexdigest())



def calculate(raw, names, baseline, options):
    scores = {}
    for name in names:
        score = read_score(raw, name)
        previous = baseline['scores'][name] if baseline else None
        if previous and any(previous[key] != score[key] for key in ('metric','samples','fingerprint')):
            raise ValueError('accuracy baseline differs in samples or scoring')
        minimum = options.get('min_scores', {}).get(name)
        if previous:
            fraction(previous['score'], 'baseline score')
            minimum = max(minimum or 0, previous['score'] - options.get('max_drop', 0))
        score.update(baseline=previous['score'] if previous else None, minimum=minimum,
                     passed=score['score'] >= minimum if minimum is not None else None)
        scores[name] = score
    return scores
