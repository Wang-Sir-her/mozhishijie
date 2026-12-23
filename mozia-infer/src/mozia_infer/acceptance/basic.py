"""Default checks are always run in order so model discovery happens first."""

import urllib.error

from ..client import StreamError, require


def models(client, options, cwd):
    data = client.request("/models").get("data")
    try:
        client.select_model(data)
    except ValueError:
        if isinstance(data, list) and client.model:
            client.record("models", False, {"model_present": False})
        raise
    client.record("models", True, {"model_present": True})
    for row in data:
        if isinstance(row, dict) and row.get("id") == client.model:
            size = row.get("max_model_len")
            if type(size) is int and size > 0:
                client.capture["info"]["context"] = size
            break


def chat(client, options, cwd):
    data = client.completion()
    client.record_chat(data)
    client.message(data["choices"][0])


def stream(client, options, cwd):
    try:
        stats = client.completion(stream=True)
    except StreamError as exc:
        client.record(
            "openai-stream",
            False,
            exc.stats,
            parameters={"stream": True},
            error_message=str(exc),
        )
        raise
    client.record("openai-stream", True, stats, parameters={"stream": True})


def expect_bad_request(client, **kwargs):
    try:
        client.chat(**kwargs)
    except urllib.error.HTTPError as exc:
        exc.close()
        require(exc.code in (400, 413, 422), f"unexpected HTTP {exc.code}")
        return exc.code
    raise ValueError("server accepted an invalid request")
