import json
import math
import re
from collections import Counter
from datetime import date
from itertools import groupby
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parent
LABELS = {"pass": "通过", "fail": "未通过", "not_run": "未执行", "disabled": "未启用"}
FIELDS = {
    "硬件环境": {"accelerator": "GPU 型号", "gpu_count": "GPU 数量", "vram_gib": "单卡显存（GiB）",
                 "cpu": "CPU", "memory_gib": "内存（GiB）"},
    "软件环境": {"os": "操作系统", "driver": "驱动版本", "runtime": "运行时版本", "engine": "推理引擎及版本"},
    "模型信息": {"model": "模型名称", "parameters": "参数量", "precision": "权重精度", "quantization": "量化方式"},
    "部署配置": {"image": "镜像版本", "context": "最大上下文（token）", "max_sequences": "最大并发（序列）",
                 "parallel": "并行策略", "startup": "启动命令（脱敏）", "environment": "环境变量"},
    "测试信息": {"period": "测试时间", "tool": "测试工具版本"},
}
POSITIVE_INTEGERS = {"gpu_count", "context", "max_sequences"}
CAPACITIES = {"vram_gib", "memory_gib"}
PUBLIC_ENV = {
    "CUDA_VISIBLE_DEVICES": r"-1|[0-9]+(?:,[0-9]+)*",
    "HIP_VISIBLE_DEVICES": r"-1|[0-9]+(?:,[0-9]+)*",
    "ROCR_VISIBLE_DEVICES": r"[0-9]+(?:,[0-9]+)*",
    "OMP_NUM_THREADS": r"[0-9]+",
    "MKL_NUM_THREADS": r"[0-9]+",
    "TOKENIZERS_PARALLELISM": r"true|false|0|1",
    "NCCL_DEBUG": r"VERSION|WARN|INFO|TRACE",
    "NCCL_P2P_DISABLE": r"0|1",
    "NCCL_IB_DISABLE": r"0|1",
}
SECRET = re.compile(
    r"(?ix)(?:\b(?:authorization|api[-_]?key|access[-_]?token|auth[-_]?token|password|secret|bearer)\b|--token\b)"
    r"[\"']?\s*(?:[=:]\s*|\s+)(?:bearer\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段：{key}")
        result[key] = value
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def check_fields(data, allowed, label):
    if not isinstance(data, dict) or set(data) - set(allowed):
        raise ValueError(f"{label} 必须是对象，且只能包含约定字段")


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 需要非空文本")
    return SECRET.sub("[凭据已隐藏]", value.strip())


def environment_lines(values):
    if not isinstance(values, dict):
        raise ValueError("environment 必须是变量名和值组成的对象")
    lines = []
    for name, value in sorted(values.items()):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError("环境变量名无效")
        if value is None:
            rendered = "未采集"
        elif not isinstance(value, str) or "\n" in value or "\r" in value:
            raise ValueError("环境变量值必须为单行字符串或 null")
        elif name in PUBLIC_ENV and re.fullmatch(PUBLIC_ENV[name], value, re.IGNORECASE):
            rendered = value
        else:
            rendered = "[已隐藏]"
        lines.append(f"{name}={rendered}")
    return "\n".join(lines) or "无"


def display(value, field):
    if value is None:
        return "未采集"
    if field == "environment":
        return environment_lines(value)
    if field in POSITIVE_INTEGERS and (type(value) is not int or value <= 0):
        raise ValueError(f"{field} 必须为正整数")
    if field in CAPACITIES and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
        raise ValueError(f"{field} 必须为正数")
    if type(value) is bool:
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    return text(value, field)


def validate_numbers(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('观测数值必须有限')
    if isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            validate_numbers(child)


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
    info = data.get("info", {})
    check_fields(info, {key for group in FIELDS.values() for key in group}, "基础信息")
    facts = {title: [(name, display(info.get(key), key), key)
                     for key, name in group.items()] for title, group in FIELDS.items()}
    facts["测试信息"].append(("用例集版本", suite["version"], "suite"))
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
    environment = Environment(loader=FileSystemLoader(ROOT), autoescape=True, undefined=StrictUndefined,
                              trim_blocks=True, lstrip_blocks=True)
    return environment.get_template("acceptance.html.j2").render(**prepare(data))
