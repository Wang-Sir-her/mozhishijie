"""Opt-in checks whose inputs and criteria match accept-2.0.0 exactly."""

import json
import urllib.error
from itertools import zip_longest

from ..client import require
from .measure import finish_reason


def dialog(client, options, cwd):
    reply = client.chat(
        "Only output the sum of 17 and 25.",
        temperature=0,
        max_tokens=options.get("max_tokens", 256),
    )["content"]
    matched = reply.strip() == "42"
    client.record(
        "dialog", matched, {"matched": matched}, http=200, expected_output="42"
    )
    require(matched, "incorrect sum")


def history(client, options, cwd):
    messages = [
        {"role": "user", "content": "Remember the code MOSS."},
        {"role": "assistant", "content": "OK"},
        {"role": "user", "content": "Reply only with the code."},
    ]
    reply = client.chat(
        messages=messages, temperature=0, max_tokens=options.get("max_tokens", 256)
    )["content"]
    matched = reply == "MOSS"
    client.record(
        "history", matched, {"matched": matched}, http=200, expected_output="MOSS"
    )
    require(matched, "conversation history mismatch")


def unicode_echo(client, options, cwd):
    sample = "中文🌏\n第二行"
    reply = client.chat(
        "Echo the following text exactly, without quotes or extra whitespace:\n"
        + sample,
        temperature=0,
        max_tokens=options.get("max_tokens", 256),
    )["content"]
    errors = sum(a != b for a, b in zip_longest(reply, sample))
    client.record(
        "unicode",
        not errors,
        {"character_differences": errors},
        http=200,
        expected_output=sample,
    )
    require(not errors, "unicode echo mismatch")


def schema(client, options, cwd):
    spec = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    fmt = {
        "type": "json_schema",
        "json_schema": {"name": "integer_value", "strict": True, "schema": spec},
    }
    reply = client.chat(
        "Return a JSON object with integer value 42 in the field value.",
        response_format=fmt,
        max_tokens=options.get("max_tokens", 256),
    )["content"]
    try:
        value = json.loads(reply)
    except ValueError:
        value = None
    valid = (
        isinstance(value, dict)
        and set(value) == {"value"}
        and type(value["value"]) is int
    )
    client.record("schema", valid, {"schema_valid": valid}, http=200)
    require(valid, "integer schema mismatch")


def limit(client, options, cwd):
    data = client.completion(
        "List the first 300 positive integers in order.", max_tokens=32, temperature=0
    )
    usage = data.get("usage") or {}
    count = usage.get("completion_tokens")
    require(type(count) is int and count >= 0, "missing completion token count")
    reason = finish_reason(data.get("choices"))
    valid = count == 32 and reason == "length"
    client.record(
        "limit",
        valid,
        {"output_tokens": count, "finish_reason": reason},
        http=200,
        parameters={"max_tokens": 32, "temperature": 0},
    )
    require(valid, "generation did not stop at 32 tokens")


def missing_messages(client, options, cwd):
    try:
        data = client.request(
            "/chat/completions", {"model": client.model, "max_tokens": 1}
        )
        status = 200
    except urllib.error.HTTPError as exc:
        with exc:
            status = exc.code
            try:
                data = json.loads(exc.read(65536))
            except ValueError:
                data = None
    has_error = isinstance(data, dict) and isinstance(data.get("error"), dict)
    valid = status in (400, 422) and has_error
    client.record(
        "openai-error", valid, {"http": status, "error_object": has_error}, http=status
    )
    require(valid, "expected HTTP 400 or 422 with an error object")


def inventory_tool():
    fn = {
        "name": "query_inventory",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
            "required": ["limit"],
            "additionalProperties": False,
        },
    }
    return {"type": "function", "function": fn}


def weather_tool():
    return {
        "type": "function",
        "function": {
            "name": "query_weather",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
                "additionalProperties": False,
            },
        },
    }


def single_tool(client, options, cwd):
    tool = inventory_tool()
    fn = tool["function"]
    answer = client.chat(
        "Call query_inventory with integer limit 3.",
        tools=[tool],
        tool_choice={"type": "function", "function": {"name": fn["name"]}},
        max_tokens=options.get("max_tokens", 256),
    )
    calls = answer.get("tool_calls") or []
    call = calls[0].get("function", {}) if calls else {}
    name = call.get("name")
    if name not in ("query_inventory", "query_weather"):
        name = "other" if name else "none"
    try:
        args = json.loads(call.get("arguments", ""))
    except (ValueError, TypeError):
        args = None
    types = {
        int: "integer",
        float: "number",
        str: "string",
        bool: "boolean",
        list: "array",
        dict: "object",
        type(None): "null",
    }
    kind = "missing"
    if isinstance(args, dict) and "limit" in args:
        kind = types[type(args["limit"])]
    valid_args = kind == "integer" and set(args) == {"limit"}
    valid = len(calls) == 1 and name == fn["name"] and valid_args
    client.record(
        "single-tool",
        valid,
        {"tool": name, "arguments_valid": valid_args, "limit_type": kind},
        http=200,
        parameters={"tool_choice": fn["name"]},
    )
    require(valid, "inventory tool or argument type mismatch")


def select_tool(client, options, cwd):
    message = client.chat(
        "Use the appropriate tool to get the weather in Beijing.",
        tools=[weather_tool(), inventory_tool()],
        tool_choice="auto",
        temperature=0,
        max_tokens=options.get("max_tokens", 256),
    )
    calls = message.get("tool_calls") or []
    name = calls[0]["function"].get("name") if calls else None
    if name not in ("query_weather", "query_inventory"):
        name = "other" if name else "none"
    valid = len(calls) == 1 and name == "query_weather"
    client.record("select-tool", valid, {"tool": name, "calls": len(calls)}, http=200)
    require(valid, "expected exactly one weather call")


def parallel_tool(client, options, cwd):
    message = client.chat(
        "Call query_weather twice in parallel, once for Beijing and once for Tokyo. Use these exact city names.",
        tools=[weather_tool()],
        parallel_tool_calls=True,
        temperature=0,
        max_tokens=options.get("max_tokens", 256),
    )
    calls = message.get("tool_calls") or []
    cities = []
    for call in calls:
        fn = call.get("function", {})
        if fn.get("name") != "query_weather":
            continue
        try:
            args = json.loads(fn.get("arguments", ""))
        except (TypeError, ValueError):
            continue
        if isinstance(args, dict) and isinstance(args.get("city"), str):
            cities.append(args["city"])
    valid = len(calls) == 2 and sorted(cities) == ["Beijing", "Tokyo"]
    client.record(
        "parallel-tool",
        valid,
        {
            "calls": len(calls),
            "distinct_cities": len(set(cities)),
            "same_turn": len(calls) >= 2,
        },
        http=200,
        parameters={"parallel_tool_calls": True},
    )
    require(valid, "expected Beijing and Tokyo in the same turn")


def tool_return(client, options, cwd):
    prompt = "Query inventory with limit 1. Once the tool returns, reply with only the stock quantity in digits."
    tool = inventory_tool()
    limit = options.get("max_tokens", 256)
    message = client.chat(
        prompt,
        tools=[tool],
        tool_choice={"type": "function", "function": {"name": "query_inventory"}},
        max_tokens=limit,
    )
    calls = message.get("tool_calls") or []
    require(
        len(calls) == 1 and calls[0]["function"]["name"] == "query_inventory",
        "inventory call missing",
    )
    messages = [
        {"role": "user", "content": prompt},
        {"role": "assistant", "content": message.get("content"), "tool_calls": calls},
        {"role": "tool", "tool_call_id": calls[0]["id"], "content": '{"stock":39}'},
    ]
    reply = client.chat(messages=messages, temperature=0, max_tokens=limit)[
        "content"
    ].strip()
    value = int(reply) if reply.isdecimal() and len(reply) < 20 else None
    client.record(
        "tool-return",
        value == 39,
        {"extracted_value": value},
        http=200,
        expected_output="39",
    )
    require(value == 39, "inventory result did not match")
