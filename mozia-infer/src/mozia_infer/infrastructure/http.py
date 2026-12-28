"""Shared OpenAI-compatible HTTP and streaming client."""

import json
import ssl
import urllib.request

from ..core.models import TargetConfig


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


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Client:
    def __init__(self, target: TargetConfig, timeout: float):
        self.target = target
        self.model = target.model
        self.timeout = timeout
        self.base = target.base_url.rstrip("/")
        if not self.base.endswith("/v1"):
            self.base += "/v1"
        self.context = None if target.verify_tls else ssl._create_unverified_context()

    def request(self, endpoint, payload=None):
        streaming = payload and payload.get("stream")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if streaming else "application/json",
        }
        body = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            self.base + endpoint, data=body, headers=headers
        )
        if self.target.api_key:
            request.add_unredirected_header(
                "Authorization", "Bearer " + self.target.api_key
            )
        with urllib.request.urlopen(
            request, timeout=self.timeout, context=self.context
        ) as response:
            require(response.status == 200, f"HTTP {response.status}")
            if streaming:
                _read_stream(response)
                return {}
            data = json.load(response)
            require(
                isinstance(data, dict) and "error" not in data,
                "invalid response object",
            )
            return data

    def models(self):
        models = self.request("/models").get("data")
        require(isinstance(models, list) and models, "empty model list")
        ids = [
            item.get("id")
            for item in models
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
        ]
        require(
            ids and (not self.target.model or self.target.model in ids),
            "target model missing from /v1/models",
        )
        if not self.model:
            require(
                len(ids) == 1, "set target.model when multiple models are available"
            )
            self.model = ids[0]
        return f"service advertised {len(ids)} model(s)"

    def chat_choice(self, prompt="Reply with the single word OK.", **options):
        data = self.request(
            "/chat/completions",
            {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "max_tokens": 32,
                **options,
            },
        )
        if options.get("stream"):
            return {}
        return data["choices"][0]

    def chat(self, prompt="Reply with the single word OK.", **options):
        choice = self.chat_choice(prompt, **options)
        if options.get("stream"):
            return {}
        message = choice["message"]
        require(isinstance(message, dict), "invalid chat message")
        if not options.get("tools"):
            require(
                isinstance(message.get("content"), str) and message["content"].strip(),
                "missing chat content",
            )
        return message
