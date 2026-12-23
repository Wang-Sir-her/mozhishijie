"""Deployment checks against an OpenAI-compatible HTTP endpoint."""

import base64
import json
import mimetypes
import re
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import TargetConfig


@dataclass(frozen=True)
class AcceptanceCheck:
    name: str
    status: str
    message: str
    latency_ms: float | None = None
    thinking_parameter: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if self.thinking_parameter is None:
            result.pop("thinking_parameter")
        return result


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


def _require(condition, message):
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
            _require(response.status == 200, f"HTTP {response.status}")
            if streaming:
                _read_stream(response)
                return {}
            data = json.load(response)
            _require(
                isinstance(data, dict) and "error" not in data,
                "invalid response object",
            )
            return data

    def models(self):
        models = self.request("/models").get("data")
        _require(isinstance(models, list) and models, "empty model list")
        ids = [
            item.get("id")
            for item in models
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
        ]
        _require(
            ids and (not self.target.model or self.target.model in ids),
            "target model missing from /v1/models",
        )
        if not self.model:
            _require(
                len(ids) == 1, "set target.model when multiple models are available"
            )
            self.model = ids[0]
        return f"service advertised {len(ids)} model(s)"

    def chat(self, prompt="Reply with the single word OK.", **options):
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
        choice = data["choices"][0]
        if "chat_template_kwargs" in options:
            reason = choice.get("finish_reason")
            _require(reason != "length", "thinking response truncated at max_tokens")
            _require(reason == "stop", "thinking response did not finish normally")
        message = choice["message"]
        _require(isinstance(message, dict), "invalid chat message")
        if not options.get("tools"):
            _require(
                isinstance(message.get("content"), str) and message["content"].strip(),
                "missing chat content",
            )
        return message


def _tools(client):
    fn = {
        "name": "weather",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    }
    msg = client.chat(
        "Use weather for Beijing.",
        tools=[{"type": "function", "function": fn}],
        tool_choice={"type": "function", "function": {"name": "weather"}},
        max_tokens=128,
    )
    call = msg["tool_calls"][0]["function"]
    _require(
        call["name"] == "weather"
        and json.loads(call["arguments"]) == {"city": "Beijing"},
        "unexpected function or arguments",
    )


def _structured(client):
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
        "additionalProperties": False,
    }
    fmt = {
        "type": "json_schema",
        "json_schema": {"name": "check", "strict": True, "schema": schema},
    }
    value = json.loads(
        client.chat("Return JSON with ok set to true", response_format=fmt)["content"]
    )
    _require(
        isinstance(value, dict) and set(value) == {"ok"} and value["ok"] is True,
        "JSON schema mismatch",
    )


def _multimodal(client, options, cwd):
    path = cwd / options["media"]
    mime = mimetypes.guess_type(str(path))[0]
    _require(
        mime
        in {
            "image/png",
            "image/jpeg",
            "image/webp",
            "audio/wav",
            "audio/x-wav",
            "audio/mpeg",
        },
        "unsupported image or audio",
    )
    _require(path.stat().st_size <= 32 * 1024**2, "media exceeds 32 MiB")
    body = base64.b64encode(path.read_bytes()).decode()
    _require(body, "empty media")
    if mime.startswith("image/"):
        part = {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{body}"}}
    else:
        part = {
            "type": "input_audio",
            "input_audio": {
                "data": body,
                "format": "mp3" if mime == "audio/mpeg" else "wav",
            },
        }
    prompt = [
        {
            "type": "text",
            "text": "Describe the image or transcribe the audio in English.",
        },
        part,
    ]
    result = client.chat(prompt, max_tokens=options.get("max_tokens", 256))["content"]
    _require(
        options.get("expected_text", "").casefold() in result.casefold(),
        "media answer mismatch",
    )


def _check_thinking(client, limit, parameter):
    for enabled in (True, False):
        message = client.chat(
            "Calculate 31 times 47. Give the final answer as digits only.",
            temperature=0,
            max_tokens=limit,
            chat_template_kwargs={parameter: enabled},
        )
        content = message["content"]
        tagged = re.findall(r"<think>(.*?)</think>", content, re.DOTALL)
        answer = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        _require(
            "<think>" not in answer and "</think>" not in answer,
            "incomplete thinking tags",
        )
        fields = [message.get("reasoning_content"), message.get("reasoning"), *tagged]
        visible = any(isinstance(field, str) and field.strip() for field in fields)
        _require(
            visible == enabled, f"reasoning visibility mismatch with flag={enabled}"
        )
        _require(
            re.search(r"(?<![\d-])1,?457(?!\d)", answer),
            f"invalid final answer with flag={enabled}",
        )


def _thinking(client, limit, parameter):
    candidates = (
        ("enable_thinking", "thinking") if parameter == "auto" else (parameter,)
    )
    errors = []
    for candidate in candidates:
        try:
            _check_thinking(client, limit, candidate)
        except urllib.error.HTTPError as exc:
            if exc.code not in (400, 422):
                raise
            exc.close()
            errors.append(f"{candidate}: HTTP {exc.code}")
        except ValueError as exc:
            errors.append(f"{candidate}: {exc}")
        else:
            return candidate
    raise ValueError("; ".join(errors))


def _repetition(client, limit):
    answer = (
        client.chat("List five distinct fruit names, one per line.", max_tokens=limit)[
            "content"
        ]
        .strip()
        .casefold()
    )
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    _require(
        len(lines) >= 5
        and len(lines) == len(set(lines))
        and not re.search(r"(.{1,64}?)\1{4,}", answer, re.DOTALL),
        "repeated output detected",
    )


def _expect_bad_request(client, **kwargs):
    try:
        client.chat(**kwargs)
    except urllib.error.HTTPError as exc:
        exc.close()
        _require(exc.code in (400, 413, 422), f"unexpected HTTP {exc.code}")
        return
    raise ValueError("server accepted an invalid request")


def _context(client):
    # Calibrate with the deployment's own prompt-token accounting, including chat template.
    limit = client.target.context_length
    _require(limit <= 4194304, "context probe exceeds 4M token limit")
    length = limit - 20
    for _ in range(6):
        prompt = " x" * length
        payload = {
            "model": client.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "max_tokens": 1,
        }
        try:
            response = client.request("/chat/completions", payload)
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code not in (400, 413, 422):
                raise
            length = max(1, length // 2)
            continue
        used = response["usage"]["prompt_tokens"]
        _require(
            type(used) is int and used > 0 and response.get("choices"),
            "invalid prompt token accounting",
        )
        if used == limit - 1:
            _expect_bad_request(client, prompt=prompt, max_tokens=2)
            return
        length = max(1, min(limit * 2, length + limit - 1 - used))
    raise ValueError(
        "could not confirm exact context boundary with usage.prompt_tokens"
    )


def _isolation(client, count):
    markers = [uuid4().hex[:12] for _ in range(count)]

    def echo(marker):
        answer = client.chat(f"Reply with only this ID: {marker}")["content"]
        _require(answer.strip() == marker, "concurrent response ID mismatch")

    with ThreadPoolExecutor(max_workers=count) as pool:
        list(pool.map(echo, markers))


def _recovery(client):
    client.chat()
    _expect_bad_request(client, max_tokens=-1)
    client.chat()


def execute(
    target: TargetConfig, timeout: float, options=None, cwd=Path(".")
) -> AcceptanceReport:
    client = Client(target, timeout)
    options = options or {}
    limit = options.get("max_tokens", 256)
    cases = {
        "model-list": client.models,
        "chat-completion": client.chat,
        "chat-stream": lambda: client.chat(stream=True),
        "tools": lambda: _tools(client),
        "structured": lambda: _structured(client),
        "multimodal": lambda: _multimodal(client, options, cwd),
        "thinking": lambda: _thinking(
            client, limit, options.get("thinking_parameter", "auto")
        ),
        "repetition": lambda: _repetition(client, limit),
        "context": lambda: _context(client),
        "isolation": lambda: _isolation(client, options.get("parallel", 3)),
        "recovery": lambda: _recovery(client),
    }
    checks = []
    for name in (
        "model-list",
        "chat-completion",
        "chat-stream",
        *options.get("checks", []),
    ):
        start = time.monotonic()
        parameter = None
        try:
            result = cases[name]()
            status, message = "pass", "ok"
            if name == "thinking":
                parameter = result
                message = f"{parameter} on/off verified"
        except (
            OSError,
            HTTPException,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            status, message = "fail", str(exc) or type(exc).__name__
        checks.append(
            AcceptanceCheck(
                name, status, message, (time.monotonic() - start) * 1000, parameter
            )
        )
    return AcceptanceReport(tuple(checks), client.model, target.base_url)
