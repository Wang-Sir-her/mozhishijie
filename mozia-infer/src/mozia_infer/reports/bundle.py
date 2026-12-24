import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..artifacts import write_json
from . import acceptance, matrix
from ..analysis.bundle import compute, export_raw, read_raw
from .common import load
from .renderer import render, write_html


def write_report(directory, report):
    html = matrix.render(report)
    write_json(directory / 'report.json', report)
    (directory / 'report.html').write_text(html, encoding='utf-8')


def generate(source: Path, output: Path):
    if output.resolve() == source.resolve():
        raise ValueError('output must be separate from input')
    if output.suffix.lower() == '.html':
        if source.is_dir():
            output.write_text(render(compute(source)), encoding='utf-8')
        else:
            write_html(source, output)
        return
    if output.suffix.lower() == '.json':
        write_json(output, compute(source))
        return
    data = read_raw(source) if source.is_dir() else load(source)
    suite = data.get('suite') if isinstance(data, dict) else None
    if output.suffix or output.exists() or suite != matrix.VERSION:
        raise ValueError('请选择新的矩阵产物目录或指定 .html 文件')
    report = matrix.aggregate(data)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staging = Path(temp) / 'result'
        staging.mkdir()
        export_raw(staging / 'raw', data)
        write_report(staging, report)
        staging.rename(output)
