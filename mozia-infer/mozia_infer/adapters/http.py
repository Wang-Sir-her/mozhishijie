from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HttpResponse:
    status: int
    data: dict[str, Any]
    latency_ms: float


class OpenAICompatibleClient:
    """Transport adapter for OpenAI-compatible model servers."""

    def __init__(self, base_url: str, verify_tls: bool = True, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.context = None if verify_tls else ssl._create_unverified_context()

    def request(self, path: str, payload: dict[str, Any] | None = None) -> HttpResponse:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.base_url + path, data=body, method="GET" if body is None else "POST", headers={"Content-Type": "application/json", "Accept": "application/json"})
        started = time.perf_counter()
        with urllib.request.urlopen(request, timeout=self.timeout, context=self.context) as response:
            raw = response.read().decode("utf-8", errors="replace")
        return HttpResponse(response.status, json.loads(raw or "{}"), (time.perf_counter() - started) * 1000)

    def list_models(self) -> HttpResponse:
        return self.request("/v1/models")

    def chat(self, model: str, streaming: bool) -> HttpResponse:
        return self.request("/v1/chat/completions", {"model": model, "messages": [{"role": "user", "content": "Reply with the single word OK."}], "max_tokens": 8, "stream": streaming})

