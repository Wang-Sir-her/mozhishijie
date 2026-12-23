import re
import urllib.error

from ..client import require
from ..config import ConfigError

PARAMETERS = ("enable_thinking", "thinking")


def validate(options, target):
    if options.get("thinking_parameter", "auto") not in ("auto", *PARAMETERS):
        raise ConfigError(
            "accept.thinking_parameter must be auto, enable_thinking or thinking"
        )


def _check_thinking(client, limit, parameter):
    for enabled in (True, False):
        choice = client.chat_choice(
            "Calculate 31 times 47. Give the final answer as digits only.",
            temperature=0,
            max_tokens=limit,
            chat_template_kwargs={parameter: enabled},
        )
        reason = choice.get("finish_reason")
        require(reason != "length", "thinking response truncated at max_tokens")
        require(reason == "stop", "thinking response did not finish normally")
        message = choice["message"]
        content = message.get("content")
        require(isinstance(content, str) and content.strip(), "missing chat content")
        tagged = re.findall(r"<think>(.*?)</think>", content, re.DOTALL)
        answer = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        require(
            "<think>" not in answer and "</think>" not in answer,
            "incomplete thinking tags",
        )
        fields = [message.get("reasoning_content"), message.get("reasoning"), *tagged]
        visible = any(isinstance(field, str) and field.strip() for field in fields)
        require(
            visible == enabled, f"reasoning visibility mismatch with flag={enabled}"
        )
        require(
            re.search(r"(?<![\d-])1,?457(?!\d)", answer),
            f"invalid final answer with flag={enabled}",
        )


def check(client, options, cwd):
    parameter = options.get("thinking_parameter", "auto")
    limit = options.get("max_tokens", 256)
    candidates = PARAMETERS if parameter == "auto" else (parameter,)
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
            client.record(
                "thinking", True, {"separated": True, "present_when_disabled": False}
            )
            return {
                "thinking_parameter": candidate,
                "message": f"{candidate} on/off verified",
            }
    raise ValueError("; ".join(errors))
