from collections import Counter
from datetime import date
from itertools import groupby

from jsonschema import Draft202012Validator

from .common import ROOT, SECRET, basic_info, check_fields, load, template_environment, text, validate_numbers
from .covers import cover

LABELS = {"pass": "通过", "fail": "未通过", "not_run": "未执行", "disabled": "未启用"}


def validate_results(results):
    validate_numbers(results)
    schema = load(ROOT / 'results.schema.json')
    error = next(Draft202012Validator(schema).iter_errors(results), None)
    if error:
        path = '.'.join(['results', *map(str, error.absolute_path)])
        raise ValueError(f'{path} 不符合验收数据规范（{error.validator}）')
    for key, entry in results.items():
        actual = entry.get('actual', {})
        if 'requests' in actual:
            completed = actual.get('completed', actual['requests'])
            if not actual['matched'] <= completed <= actual['requests'] or actual.get('cross_contamination', 0) > completed:
                raise ValueError(f'results.{key}.actual 请求计数不一致')
    return schema['$defs']


def observation_rows(entries, fields):
    records = []
    for entry in entries:
        record = []
        for field in fields:
            if field not in entry:
                continue
            value = entry[field]
            if isinstance(value, str):
                value = SECRET.sub('[凭据已隐藏]', value)
            record.append((field, value))
        records.append(record)
    return records


def summarize(rows):
    counts = Counter(row["status"] for row in rows)
    enabled = len(rows) - counts["disabled"]
    executed = counts["pass"] + counts["fail"]
    verdict = "fail" if counts["fail"] else "not_run" if counts["not_run"] else "pass" if enabled else "disabled"
    return {
        "counts": {key: counts[key] for key in LABELS},
        "enabled": enabled, "executed": executed, "verdict": verdict,
        "rate": f'{counts["pass"] / enabled:.1%}' if enabled else "—",
    }


def prepare(data):
    suite = load(ROOT / "suite.json")
    check_fields(data, {"demo", "service", "scenario", "date", "suite", "info", "disabled", "results"}, "报告")
    if data.get("suite") != suite["version"] or type(data.get("demo")) is not bool:
        raise ValueError("必须指定匹配的套件版本和布尔值 demo")
    facts = basic_info(data)
    known = {key for chapter in suite["chapters"] for group in chapter["groups"].values() for key in group}
    disabled = data.get("disabled", [])
    if not isinstance(disabled, list) or any(not isinstance(key, str) or key not in known for key in disabled):
        raise ValueError("未启用清单必须使用套件内的用例名称")
    results = data.get("results", {})
    check_fields(results, known - set(disabled), "观测结果")
    definitions = validate_results(results)
    chapters = []
    for chapter in suite["chapters"]:
        rows = []
        for group, cases in chapter["groups"].items():
            for key, (name, request, expected) in cases.items():
                status = "disabled" if key in disabled else "not_run"
                actual = {}
                records = []
                if key in results:
                    entry = results[key]
                    status = entry['status']
                    if status != 'not_run':
                        actual = {field: entry['actual'][field] for field in definitions[key]['properties']}
                        records = observation_rows(entry.get('observations', []), definitions['observation']['properties'])
                rows.append(dict(key=key, group=group, name=name, request=request, expected=expected,
                                 actual=actual, status=status, records=records))
        groups = [(group, list(cases)) for group, cases in groupby(rows, key=lambda row: row["group"])]
        chapters.append(dict(key=chapter["key"], title=chapter["title"], rows=rows, groups=groups, **summarize(rows)))
    all_rows = [row for chapter in chapters for row in chapter["rows"]]
    return dict(demo=data["demo"], service=text(data.get("service"), "service"),
                scenario=text(data.get("scenario"), "scenario"),
                date=date.fromisoformat(text(data.get("date"), "date")).isoformat(),
                suite=suite["version"], facts=facts, labels=LABELS, chapters=chapters,
                total=summarize(all_rows), rows=all_rows)


def render(data):
    environment = template_environment()
    return environment.get_template("acceptance.html.j2").render(covers=cover('accept'), **prepare(data))
