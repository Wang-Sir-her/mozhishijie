from .common import template_environment


COVERS = {
    'accept': ('部署能力验收', 'Acceptance'),
    'matrix': ('性能基线测试', 'Performance Baseline'),
    'capacity': ('在线容量测试', 'Capacity'),
    'stress': ('极限压力测试', 'Stress'),
    'soak': ('长稳测试', 'Soak'),
    'replay': ('流量回放测试', 'Traffic Replay'),
}


def cover(kind):
    title, english = COVERS[kind]
    return [(kind, title, english)]


def gallery():
    return template_environment().get_template('layout.html.j2').render(
        gallery=True, covers=[(kind, *names) for kind, names in COVERS.items()],
        service='Demo-32B · 对话服务', date='2026-12-23', demo=True)


if __name__ == '__main__':
    print(gallery())
