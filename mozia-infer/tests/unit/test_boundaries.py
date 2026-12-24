import ast
from importlib.util import resolve_name
from pathlib import Path
import unittest


class Boundaries(unittest.TestCase):
    def test_dependency_direction(self):
        root = Path(__file__).resolve().parents[2] / 'src' / 'mozia_infer'
        layers = {
            'core': set(),
            'infrastructure': {'core'},
            'analysis': {'core', 'infrastructure'},
            'collectors': {'core', 'infrastructure'},
            'executors': {'core', 'infrastructure'},
            'workloads': {'core', 'infrastructure', 'analysis'},
            'workflows': {'core', 'infrastructure', 'analysis', 'executors', 'workloads'},
        }
        for layer, allowed in layers.items():
            for path in (root / layer).rglob('*.py'):
                if path == root / 'executors' / 'performance.py':
                    continue
                package = '.'.join(path.parent.relative_to(root.parent).parts)
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.ImportFrom):
                        imports = [resolve_name('.' * node.level + (node.module or ''), package)]
                        if imports == ['mozia_infer']:
                            imports = ['mozia_infer.' + alias.name for alias in node.names]
                    elif isinstance(node, ast.Import):
                        imports = [alias.name for alias in node.names]
                    else:
                        continue
                    for module in imports:
                        if module.startswith('mozia_infer.'):
                            self.assertIn(module.split('.')[1], allowed | {layer}, f'{path}:{node.lineno}')
                        if layer != 'reports':
                            self.assertNotEqual(module.split('.')[0], 'jinja2', str(path))
