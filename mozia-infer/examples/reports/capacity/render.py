from pathlib import Path

from mozia_infer.reports.common import basic_info, load, template_environment, text


if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    data = load(folder / 'report.json')
    template = template_environment().get_template('capacity.html.j2')
    html = template.render(facts=basic_info(data), service=text(data.pop('service'), 'service'), **data)
    (folder / 'report.html').write_text(html, encoding='utf-8')
