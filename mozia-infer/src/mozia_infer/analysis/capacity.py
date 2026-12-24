import math
from ..core.results import ErrorType, failure

def classify(row, limits, duration, minimum=2):
    rate = row.get('requested_rate')
    if not rate or 'achieved_rate' not in row or 'send_duration' not in row:
        return 'missing'
    if (row['requests'] < minimum or row['achieved_rate'] < rate * limits['load'] or
            row['requests'] < rate * duration * limits['load'] or
            row['send_duration'] + 1/rate < duration * limits['load']):
        return 'invalid'
    if row['successes'] and 'attainment' not in row:
        return 'missing'
    return 'pass' if (row['successes'] and 1-row['error_rate'] >= limits['success'] and
                      row['attainment'] >= limits['attainment']) else 'fail'
