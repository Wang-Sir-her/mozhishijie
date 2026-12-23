from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any, Callable

from ..adapters.http import OpenAICompatibleClient


class DeploymentAcceptanceService:
    def __init__(self, client: OpenAICompatibleClient, model: str) -> None:
        self.client = client
        self.model = model

    def run(self, report_writer: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        checks = [self._check_models(), self._check_chat(False), self._check_chat(True)]
        report = {"passed": all(item["status"] == "pass" for item in checks), "model": self.model, "base_url": self.client.base_url, "checks": checks}
        if report_writer:
            report_writer(report)
        return report

    def _check_models(self) -> dict[str, Any]:
        return self._safe("model-list", lambda response: self._models_result(response))

    def _models_result(self, response) -> dict[str, Any]:
        models = response.data.get("data")
        if response.status != 200 or not isinstance(models, list):
            return {"status": "fail", "message": f"expected /v1/models data list, received HTTP {response.status}", "latency_ms": response.latency_ms}
        if self.model and not any(item.get("id") == self.model for item in models if isinstance(item, dict)):
            return {"status": "fail", "message": f"configured model {self.model!r} was not advertised by the service", "latency_ms": response.latency_ms}
        return {"status": "pass", "message": f"service advertised {len(models)} model(s)", "latency_ms": response.latency_ms}

    def _check_chat(self, streaming: bool) -> dict[str, Any]:
        name = "chat-stream" if streaming else "chat-completion"
        return self._safe(name, lambda response: {"status": "pass", "message": "streaming endpoint returned a valid response" if streaming else "chat completion returned choices", "latency_ms": response.latency_ms} if response.status == 200 and (streaming or isinstance(response.data.get("choices"), list)) else {"status": "fail", "message": f"endpoint returned HTTP {response.status} or invalid choices", "latency_ms": response.latency_ms})

    def _safe(self, name: str, operation: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
        try:
            result = operation(self.client.list_models() if name == "model-list" else self.client.chat(self.model, name == "chat-stream"))
            return {"name": name, **result}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            return {"name": name, "status": "fail", "message": str(exc), "latency_ms": None}
