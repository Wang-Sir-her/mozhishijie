"""Normalize captured observations without inventing missing measurements."""
from .common import basic_info, template_environment, validate_numbers

VERSION = 'runtime-1.0.0'
TITLES = {
    'accept': ('部署能力验收', 'Acceptance'), 'accuracy': ('任务精度回归', 'Accuracy'),
    'capacity': ('容量与压力测试', 'Capacity & Stress'), 'stress': ('容量与压力测试', 'Capacity & Stress'),
    'matrix': ('性能基线测试', 'Performance Baseline'), 'soak': ('长稳测试', 'Soak'),
    'replay': ('流量回放测试', 'Traffic Replay'),
}


def render(data):
    validate_numbers(data)
    if type(data.get('demo')) is not bool:
        raise ValueError('missing demo flag')
    kind = data['kind']
    title, english = TITLES.get(kind, (kind, 'Performance'))
    cover = {'accuracy': 'accept', 'stress': 'capacity'}.get(kind, kind if kind in TITLES else 'matrix')
    return template_environment().get_template('runtime.html.j2').render(
        facts=basic_info(data), subject=title, covers=[(cover, title, english)], **data)
