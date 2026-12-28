"""Default checks are always run in order so model discovery happens first."""

import urllib.error

from ...infrastructure.http import require


def models(client, options, cwd):
    client.models()


def chat(client, options, cwd):
    client.chat()


def stream(client, options, cwd):
    client.chat(stream=True)


def expect_bad_request(client, **kwargs):
    try:
        client.chat(**kwargs)
    except urllib.error.HTTPError as exc:
        exc.close()
        require(exc.code in (400, 413, 422), f"unexpected HTTP {exc.code}")
        return
    raise ValueError("server accepted an invalid request")
