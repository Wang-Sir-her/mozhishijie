from ..analysis.acceptance import *
from .common import template_environment
from .covers import cover


def render(data):
    environment = template_environment()
    return environment.get_template("acceptance.html.j2").render(covers=cover('accept'), **prepare(data))
