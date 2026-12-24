import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

def merge_config(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        result[key] = (
            merge_config(result[key], value)
            if isinstance(value, Mapping) and isinstance(result.get(key), dict)
            else deepcopy(value)
        )
    return result


SECRET = re.compile(
    r"api[_-]?key|password|secret|authorization|credential|^token$|[_-](token|key)$|headers|cookie|^env$|extra_args|inference_perf_command",
    re.IGNORECASE,
)


def redact(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key == "env" and isinstance(item, dict):
                result[key] = dict.fromkeys(item, "***")
            elif (
                key == "inference_perf_command"
                and isinstance(item, str)
                and not any(c.isspace() for c in item)
            ):
                result[key] = item
            elif item and SECRET.search(str(key)):
                result[key] = "***"
            else:
                result[key] = redact(item)
        return result
    if isinstance(value, (list, tuple)):
        return [redact(x) for x in value]
    return value
