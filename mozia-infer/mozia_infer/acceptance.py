from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import ConfigError, load_config
from .adapters.http import OpenAICompatibleClient
from .services.acceptance import DeploymentAcceptanceService


@dataclass(frozen=True)
class AcceptanceCheck:
    name: str
    status: str
    message: str
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AcceptanceReport:
    checks: tuple[AcceptanceCheck, ...]
    model: str
    base_url: str

    @property
    def passed(self) -> bool:
        return all(check.status == "pass" for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "model": self.model, "base_url": self.base_url, "checks": [check.to_dict() for check in self.checks]}


def _context(config) -> ssl.SSLContext | None:
    return None if config.target.verify_tls else ssl._create_unverified_context()


def _request(url: str, payload: dict[str, Any] | None, timeout: float, context: ssl.SSLContext | None) -> tuple[int, dict[str, Any], float]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="GET" if body is None else "POST", headers={"Content-Type": "application/json", "Accept": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
        raw = response.read().decode("utf-8", errors="replace")
    return response.status, json.loads(raw or "{}"), (time.perf_counter() - started) * 1000


def _check_models(config, timeout: float) -> AcceptanceCheck:
    try:
        status, data, latency = _request(config.target.base_url.rstrip("/") + "/v1/models", None, timeout, _context(config))
        models = data.get("data")
        if status != 200 or not isinstance(models, list):
            return AcceptanceCheck("model-list", "fail", f"expected /v1/models data list, received HTTP {status}", latency)
        if config.target.model and not any(item.get("id") == config.target.model for item in models if isinstance(item, dict)):
            return AcceptanceCheck("model-list", "fail", f"configured model {config.target.model!r} was not advertised by the service", latency)
        return AcceptanceCheck("model-list", "pass", f"service advertised {len(models)} model(s)", latency)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return AcceptanceCheck("model-list", "fail", f"could not query /v1/models: {exc}")


def _check_chat(config, timeout: float, streaming: bool) -> AcceptanceCheck:
    name = "chat-stream" if streaming else "chat-completion"
    payload = {"model": config.target.model, "messages": [{"role": "user", "content": "Reply with the single word OK."}], "max_tokens": 8, "stream": streaming}
    try:
        status, data, latency = _request(config.target.base_url.rstrip("/") + "/v1/chat/completions", payload, timeout, _context(config))
        if status != 200:
            return AcceptanceCheck(name, "fail", f"endpoint returned HTTP {status}", latency)
        if streaming:
            return AcceptanceCheck(name, "pass", "streaming endpoint returned a valid response", latency)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return AcceptanceCheck(name, "fail", "response did not contain choices", latency)
        return AcceptanceCheck(name, "pass", "chat completion returned choices", latency)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return AcceptanceCheck(name, "fail", f"could not call chat endpoint: {exc}")


def run_acceptance(config_path: str | Path, *, timeout: float | None = None) -> AcceptanceReport:
    config = load_config(config_path)
    request_timeout = timeout or min(float(config.execution.timeout_seconds), 30.0)
    raw = DeploymentAcceptanceService(OpenAICompatibleClient(config.target.base_url, config.target.verify_tls, request_timeout), config.target.model).run()
    checks = tuple(AcceptanceCheck(item["name"], item["status"], item["message"], item.get("latency_ms")) for item in raw["checks"])
    report = AcceptanceReport(checks, config.target.model, config.target.base_url)
    output = Path(config.output.directory.replace("{timestamp}", time.strftime("%Y%m%d-%H%M%S")))
    if not output.is_absolute(): output = Path(config_path).resolve().parent / output
    output.mkdir(parents=True, exist_ok=True)
    (output / "acceptance-report.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return report
