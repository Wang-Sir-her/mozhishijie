import json
import math
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parent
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


def basic_info(data):
    info = data.get("info", {})
    check_fields(info, {key for group in FIELDS.values() for key in group}, "基础信息")
    facts = {title: [(name, display(info.get(key), key), key)
                     for key, name in group.items()] for title, group in FIELDS.items()}
    facts["测试信息"].append(("用例集版本", data["suite"], "suite"))
    return facts


def template_environment():
    return Environment(loader=FileSystemLoader(ROOT), autoescape=True, undefined=StrictUndefined,
                       trim_blocks=True, lstrip_blocks=True)
