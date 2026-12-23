"""Build accept-2.0.0 records from measured fields, never from sample results."""

import ipaddress
import json
import re
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .. import __version__
from ..artifacts import write_json
from ..config import ConfigError
from ..environment import _resources
from .acceptance import (
    FIELDS,
    PUBLIC_ENV,
    ROOT,
    SECRET,
    check_fields,
    display,
    load,
    render,
)


def load_info(path):
    info = load(path)
    fields = {name for group in FIELDS.values() for name in group}
    check_fields(info, fields - {"tool", "period", "model"}, "部署信息")
    clean = {}
    for key, value in info.items():
        if value is None:
            continue
        display(value, key)
        if key == "environment":
            clean[key] = {
                name: val
                for name, val in value.items()
                if name in PUBLIC_ENV
                and isinstance(val, str)
                and re.fullmatch(PUBLIC_ENV[name], val, re.IGNORECASE)
            }
            if value and not clean[key]:
                del clean[key]
        elif isinstance(value, str):
            clean[key] = SECRET.sub("[凭据已隐藏]", value)
        else:
            clean[key] = value
    return clean


def sglang_info(endpoint):
    """Read selected public deployment fields from an explicitly named SGLang node."""
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/", "/get_server_info")
    ):
        raise ValueError("请指定 SGLang 节点的 HTTP(S) 地址")
    url = f"{parsed.scheme}://{parsed.netloc}/get_server_info"
    with urllib.request.urlopen(url, timeout=5) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ConfigError("SGLang 服务信息格式错误")
    info = {}
    for src, dst in [
        ("context_length", "context"),
        ("max_running_requests", "max_sequences"),
    ]:
        value = data.get(src)
        if type(value) is int and value > 0:
            info[dst] = value
    for src, dst in [("version", "engine"), ("quantization", "quantization")]:
        value = data.get(src)
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.+:-]{1,100}", value):
            info[dst] = f"SGLang {value}" if src == "version" else value
    parts = []
    for name in ("tp", "pp", "dp"):
        value = data.get(name + "_size")
        if type(value) is int and value > 0:
            parts.append(f"{name.upper()}={value}")
    if parts:
        role = {"prefill": "预填充节点", "decode": "解码节点"}.get(
            str(data.get("disaggregation_mode")), "服务节点"
        )
        info["parallel"] = role + " " + " / ".join(parts)
    if not info:
        raise ValueError("未读取到部署参数，请指定 SGLang 工作节点地址")
    return info


def local_service(url):
    host = urlsplit(url).hostname
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def begin(config, cwd, hardware, report_info):
    info = {}
    if local_service(config.target.base_url) and config.target.server_type != "mock":
        if hardware is None:
            hardware = {}
            # Standalone accept has no previous environment report.
            list(_resources(config, cwd, hardware))
        info.update(hardware)
    if report_info:
        info.update(report_info)
    start = datetime.now(timezone.utc)
    info.update(
        tool=f"mozia-infer {__version__}", period=start.isoformat(timespec="seconds")
    )
    return {
        "demo": config.target.server_type == "mock",
        "scenario": "部署验收",
        "date": start.date().isoformat(),
        "suite": load(ROOT / "suite.json")["version"],
        "info": info,
        "disabled": [],
        "results": {},
    }


def export(directory, data, report, api_key):
    info = data["info"]
    info["period"] += " – " + datetime.now(timezone.utc).isoformat(timespec="seconds")
    if report.model:
        info["model"] = SECRET.sub("[凭据已隐藏]", report.model)
    if api_key:
        for field, value in info.items():
            if isinstance(value, str):
                info[field] = value.replace(api_key, "[凭据已隐藏]")
    data["service"] = info.get("model", "推理服务")
    html = render(data)
    write_json(directory / "acceptance.json", data)
    (directory / "acceptance.html").write_text(html, encoding="utf-8", newline="\n")
