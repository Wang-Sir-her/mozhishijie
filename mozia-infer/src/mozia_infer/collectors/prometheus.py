"""Fetch existing Prometheus series for exactly the recorded run window."""
import json
import math
from http.client import HTTPException
from statistics import mean
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

from ..infrastructure.artifacts import write_json
from ..core.models import ConfigError
from ..core.checks import boolean, integer, keys, mapping, string


def validate_monitoring(settings):
    if not settings:
        return
    keys(settings, {'url', 'queries', 'step_s', 'required'}, 'monitoring')
    url = urlsplit(string(settings.get('url'), 'monitoring.url', True))
    if url.scheme not in ('http', 'https') or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ConfigError('invalid monitoring.url')
    integer(settings.get('step_s', 15), 'step_s', 1)
    boolean(settings.get('required', False), 'required')
    queries = mapping(settings.get('queries'), 'monitoring.queries')
    if not queries:
        raise ConfigError('monitoring.queries is empty')
    for label, query in queries.items():
        string(label, 'monitoring label', True)
        string(query, 'PromQL', True)


def query_range(settings, query, start, end):
    step = settings.get('step_s', 15)
    samples = {}
    cursor = start
    while cursor <= end:
        stop = min(end, cursor + step * 9999)
        params = urlencode(dict(query=query, start=cursor, end=stop, step=step))
        with urlopen(settings['url'].rstrip('/') + '/api/v1/query_range?' + params, timeout=10) as response:
            payload = json.load(response)
        if (payload['status'] != 'success' or payload.get('warnings') or
                payload['data']['resultType'] != 'matrix'):
            raise ValueError('invalid query response')
        series, = payload['data']['result']
        for stamp, value in series['values']:
            if not start <= stamp <= end or not math.isfinite(float(value)) or stamp in samples:
                raise ValueError('invalid sample')
            samples[stamp] = float(value)
        cursor = stop + step
    return sorted(samples.items())


def collect(settings, directory, start, end):
    if not settings:
        return {}
    start = round(start, 3)
    end = round(end, 3)
    raw = directory / 'raw'
    raw.mkdir(mode=0o700, exist_ok=True)
    expected = math.floor((end - start) / settings.get('step_s', 15)) + 1
    rows = {}
    series = {}
    for label, query in settings['queries'].items():
        try:
            samples = query_range(settings, query, start, end)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError):
            samples = []
        series[label] = samples
        values = [value for _, value in samples]
        rows[label] = dict(count=len(values), expected=expected, mean=mean(values) if values else None,
                           peak=max(values, default=None), complete=len(values) == expected)
    write_json(raw/'prometheus.json', dict(start=start, end=end, series=series))
    return rows
