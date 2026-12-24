import json

from ...infrastructure.http import require


def tools(client, options, cwd):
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
    require(
        call["name"] == "weather"
        and json.loads(call["arguments"]) == {"city": "Beijing"},
        "unexpected function or arguments",
    )


def structured(client, options, cwd):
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
    require(
        isinstance(value, dict) and set(value) == {"ok"} and value["ok"] is True,
        "JSON schema mismatch",
    )
