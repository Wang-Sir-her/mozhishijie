from jinja2 import Environment, FileSystemLoader, StrictUndefined
from ..core.evidence import ROOT, SECRET, basic_info, check_fields, environment_lines, load, text, unique_fields, validate_numbers


def template_environment():
    return Environment(loader=FileSystemLoader([ROOT.parent / 'templates', ROOT.parent / 'assets']), autoescape=True, undefined=StrictUndefined,
                       trim_blocks=True, lstrip_blocks=True)
