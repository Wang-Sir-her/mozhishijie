from ..analysis.accuracy import calculate
from ..core.evidence import load
from ..core.results import ErrorType, failure
from ..executors import evalscope
from ..infrastructure.artifacts import write_json


def execute(config, directory, cwd):
    result = evalscope.execute(config, directory, cwd)
    if result.get('status') != 'passed':
        return result
    raw = directory / 'raw'
    try:
        evidence = load(raw / 'evaluation.json')
        protocol = evidence['protocol']
        scores = calculate(raw, evidence['names'], evidence['baseline'], evidence['options'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return result | failure(ErrorType.VALIDATION, f'invalid EvalScope results: {exc}')
    write_json(directory/'accuracy.json', dict(protocol=protocol, scores=scores))
    if any(score['passed'] is False for score in scores.values()):
        return result | failure(ErrorType.THRESHOLD, 'accuracy threshold not met')
    return result | {'status':'passed'}
