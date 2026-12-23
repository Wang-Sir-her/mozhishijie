"""Capture only measured fields allowed by the acceptance suite."""

from time import monotonic

from ..client import Client


class AcceptanceClient(Client):
    def __init__(self, target, timeout, capture):
        super().__init__(target, timeout)
        self.started = monotonic()
        self.capture = capture if capture is not None else {"results": {}, "info": {}}

    def record(self, key, passed, actual, **evidence):
        observation = {
            "protocol": "openai_models" if key == "models" else "openai_chat",
            "duration_ms": round((monotonic() - self.started) * 1000, 3),
            **evidence,
        }
        self.capture["results"][key] = {
            "status": "pass" if passed else "fail",
            "actual": actual,
            "observations": [observation],
        }

    def record_chat(self, data):
        choices = data.get("choices")
        if isinstance(choices, list):
            reason = finish_reason(choices)
            self.record(
                "chat",
                bool(choices) and reason != "missing",
                {"choices": len(choices), "finish_reason": reason},
                http=200,
            )
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return
        counts = {
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
        }
        if all(type(v) is int and v >= 0 for v in counts.values()):
            self.record(
                "openai-usage",
                counts["input_tokens"] + counts["output_tokens"]
                == counts["total_tokens"],
                counts,
                http=200,
            )


def finish_reason(choices):
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return "missing"
    reason = choices[0].get("finish_reason")
    if not isinstance(reason, str) or not reason.strip():
        return "missing"
    if reason in (
        "stop",
        "length",
        "content_filter",
        "tool_calls",
        "function_call",
        "eos",
        "end_turn",
        "max_tokens",
        "stop_sequence",
        "refusal",
        "tool_use",
    ):
        return reason
    return "other"
