import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from ..client import require
from ..config import ConfigError
from ..config.validate import integer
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
        return answer.strip()

    with ThreadPoolExecutor(max_workers=count) as pool:
        answers = list(pool.map(echo, markers))
    if count == 16:
        matched = sum(a == m for a, m in zip(answers, markers, strict=True))
        contaminated = sum(
            any(other in answer for other in markers if other != marker)
            for answer, marker in zip(answers, markers, strict=True)
        )
        client.record(
            "isolation",
            matched == count and not contaminated,
            {
                "requests": count,
                "completed": len(answers),
                "matched": matched,
                "cross_contamination": contaminated,
            },
            concurrency=count,
        )
    require(answers == markers, "concurrent response ID mismatch")


def recovery(client, options, cwd):
    client.chat()
    rejected = expect_bad_request(client, max_tokens=-1)
    try:
        client.chat()
    except urllib.error.HTTPError as exc:
        client.record(
            "recovery",
            False,
            {"invalid_http": rejected, "followup_http": exc.code},
            http=exc.code,
        )
        raise
    client.record("recovery", True, {"invalid_http": rejected, "followup_http": 200})
