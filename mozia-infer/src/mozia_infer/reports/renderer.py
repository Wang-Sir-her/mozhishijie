"""Render a saved report without loading engine settings or raw observations."""
from jinja2 import TemplateError

from ..core.evidence import load
from . import acceptance, matrix, runtime


def render(data):
    suite = data.get('suite')
    if suite == runtime.VERSION:
        return runtime.render(data)
    if suite in (matrix.VERSION, matrix.REPORT_VERSION):
        return matrix.render(data)
    return acceptance.render(data)


def write_html(source, output):
    try:
        output.write_text(render(load(source)), encoding='utf-8')
    except (TemplateError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError(f'invalid report or template: {exc}') from exc
