"""Shared OpenAI-compatible HTTP and streaming client."""

import json
import ssl
import urllib.request

from .config import TargetConfig


class StreamError(ValueError):
    def __init__(self, message, chunks=0, assembled=False, done=False):
        super().__init__(message)
        self.stats = {"chunks": chunks, "assembled": assembled, "done": done}


def _read_stream(response) -> dict:
    if response.headers.get_content_type() != "text/event-stream":
        raise StreamError("expected a text/event-stream response")
    has_content = False
    chunks = 0
    for line in response:
        if not line.startswith(b"data:"):
            continue
        event = line[5:].strip()
        if event == b"[DONE]":
            if not has_content:
                raise StreamError("stream contained no text", chunks, done=True)
            return {"chunks": chunks, "assembled": has_content, "done": True}
        chunks += 1
        try:
            chunk = json.loads(event)
        except ValueError as exc:
            raise StreamError("invalid stream chunk", chunks) from exc
        if not isinstance(chunk, dict) or "error" in chunk:
            raise StreamError("invalid stream chunk", chunks)
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if (
                isinstance(delta, dict)
                and isinstance(delta.get("content"), str)
                and delta["content"]
            ):
                has_content = True
    raise StreamError("stream ended before [DONE]", chunks, has_content)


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
                return _read_stream(response)
            data = json.load(response)
            require(
                isinstance(data, dict) and "error" not in data,
                "invalid response object",
            )
            return data

    def models(self):
        return self.select_model(self.request("/models").get("data"))

    def select_model(self, models):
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

    def completion(self, prompt="Reply with the single word OK.", **options):
        return self.request(
            "/chat/completions",
            {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "max_tokens": 32,
                **options,
            },
        )

    def chat_choice(self, prompt="Reply with the single word OK.", **options):
        data = self.completion(prompt, **options)
        if options.get("stream"):
            return {}
        return data["choices"][0]

    def chat(self, prompt="Reply with the single word OK.", **options):
        choice = self.chat_choice(prompt, **options)
        if options.get("stream"):
            return {}
        return self.message(choice, options.get("tools"))

    @staticmethod
    def message(choice, tools=None):
        message = choice["message"]
        require(isinstance(message, dict), "invalid chat message")
        if not tools:
            require(
                isinstance(message.get("content"), str) and message["content"].strip(),
                "missing chat content",
            )
        return message
