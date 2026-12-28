import urllib.error

from ...infrastructure.http import require
from ...core.models import ConfigError
from .basic import expect_bad_request


def validate(options, target):
    if not target.context_length:
        raise ConfigError("context requires target.context_length")


def check(client, options, cwd):
    # Calibrate with the deployment's own prompt-token accounting, including chat template.
    limit = client.target.context_length
    require(limit <= 4194304, "context probe exceeds 4M token limit")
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
        require(
            type(used) is int and used > 0 and response.get("choices"),
            "invalid prompt token accounting",
        )
        if used == limit - 1:
            expect_bad_request(client, prompt=prompt, max_tokens=2)
            return
        length = max(1, min(limit * 2, length + limit - 1 - used))
    raise ValueError(
        "could not confirm exact context boundary with usage.prompt_tokens"
    )
