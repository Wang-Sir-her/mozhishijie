"""Deployment checks against an OpenAI-compatible HTTP endpoint."""

import json
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from http.client import HTTPException
from typing import Any

from ..config import TargetConfig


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
        return {
            "passed": self.passed,
            "model": self.model,
            "base_url": self.base_url,
            "checks": [check.to_dict() for check in self.checks],
        }


def _read_stream(response) -> None:
    if response.headers.get_content_type() != "text/event-stream":
        raise ValueError("expected a text/event-stream response")
    has_content = False
    for line in response:
        if not line.startswith(b"data:"):
            continue
        event = line[5:].strip()
        if event == b"[DONE]":
            if not has_content:
                raise ValueError("stream contained no text")
            return
        chunk = json.loads(event)
        if not isinstance(chunk, dict) or "error" in chunk:
            raise ValueError("invalid stream chunk")
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if (
                isinstance(delta, dict)
                and isinstance(delta.get("content"), str)
                and delta["content"]
            ):
                has_content = True
    raise ValueError("stream ended before [DONE]")


def _check_response(response, name: str, model: str) -> str:
    if response.status != 200:
        raise ValueError(f"HTTP {response.status}")
    if name == "chat-stream":
        _read_stream(response)
        return "received streamed text and [DONE]"
    data = json.load(response)
    if not isinstance(data, dict):
        raise TypeError("expected a JSON object")
    if name == "model-list":
        models = data.get("data")
        if not isinstance(models, list) or not models:
            raise ValueError("expected a non-empty model list")
        if model and not any(
            isinstance(item, dict) and item.get("id") == model for item in models
        ):
            raise ValueError(f"configured model {model!r} was not advertised")
        return f"service advertised {len(models)} model(s)"
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("missing chat choices")
    message = choices[0].get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise ValueError("missing chat content")
    return "chat completion returned text"


def _check(target: TargetConfig, name: str, timeout: float) -> AcceptanceCheck:
    base = target.base_url.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    streaming = name == "chat-stream"
    body = None
    endpoint = "/models"
    if name != "model-list":
        endpoint = "/chat/completions"
        body = json.dumps(
            {
                "model": target.model,
                "messages": [
                    {"role": "user", "content": "Reply with the single word OK."}
                ],
                "max_tokens": 8,
                "stream": streaming,
            }
        ).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if streaming else "application/json",
    }
    context = None if target.verify_tls else ssl._create_unverified_context()
    started = time.perf_counter()
    try:
        request = urllib.request.Request(base + endpoint, data=body, headers=headers)
        with urllib.request.urlopen(
            request, timeout=timeout, context=context
        ) as response:
            message = _check_response(response, name, target.model)
        status = "pass"
    except urllib.error.HTTPError as exc:
        exc.close()
        status, message = "fail", str(exc)
    except (OSError, HTTPException, ValueError, TypeError) as exc:
        status, message = "fail", str(exc)
    return AcceptanceCheck(
        name, status, message, (time.perf_counter() - started) * 1000
    )


def execute(target: TargetConfig, timeout: float) -> AcceptanceReport:
    checks = tuple(
        _check(target, name, timeout)
        for name in ("model-list", "chat-completion", "chat-stream")
    )
    return AcceptanceReport(checks, target.model, target.base_url)
