from ..analysis.matrix import *
from .common import template_environment
from .covers import cover


def render(data):
    return template_environment().get_template('matrix.html.j2').render(
        covers=cover('matrix'), resources=data.get('monitoring', {}), run_status=data.get('run_status'), **prepare(data))
