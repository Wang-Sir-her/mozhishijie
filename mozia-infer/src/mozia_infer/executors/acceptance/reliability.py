import re
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from ...infrastructure.http import require
from ...core.models import ConfigError
from ...core.checks import integer
from .basic import expect_bad_request


def repetition(client, options, cwd):
    limit = options.get("max_tokens", 256)
    answer = (
        client.chat("List five distinct fruit names, one per line.", max_tokens=limit)[
            "content"
        ]
        .strip()
        .casefold()
    )
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    require(
        len(lines) >= 5
        and len(lines) == len(set(lines))
        and not re.search(r"(.{1,64}?)\1{4,}", answer, re.DOTALL),
        "repeated output detected",
    )


def validate_isolation(options, target):
    if not 2 <= integer(options.get("parallel", 3), "parallel") <= 32:
        raise ConfigError("parallel must be 2..32")


def isolation(client, options, cwd):
    count = options.get("parallel", 3)
    markers = [uuid4().hex[:12] for _ in range(count)]

    def echo(marker):
        answer = client.chat(f"Reply with only this ID: {marker}")["content"]
        require(answer.strip() == marker, "concurrent response ID mismatch")

    with ThreadPoolExecutor(max_workers=count) as pool:
        list(pool.map(echo, markers))


def recovery(client, options, cwd):
    client.chat()
    expect_bad_request(client, max_tokens=-1)
    client.chat()
