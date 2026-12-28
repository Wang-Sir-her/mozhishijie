import os
import json
from pathlib import Path
import yaml

from ..core.settings import SECRET, redact

def result_directory(config_path: Path, template: str, timestamp: str) -> Path:
    return config_path.resolve().parent / template.replace("{timestamp}", timestamp)


def write_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def secrets(config):
    found = set()

    def visit(value, masked=False):
        if isinstance(value, dict):
            for key, item in value.items():
                visit(item, masked or bool(SECRET.search(str(key))))
        elif isinstance(value, (list, tuple)):
            for item in value:
                visit(item, masked)
        elif masked and isinstance(value, str) and value:
            found.add(value)

    visit(config.target.api_key, True)
    for test in config.tests.values():
        visit(test.inference_perf)
    visit(config.execution.env)
    return sorted(found, key=len, reverse=True)


def clean_file(path, hidden):
    if not hidden:
        return
    if path.suffix == ".yaml":
        try:
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeError):
            pass
        else:
            path.write_text(
                yaml.safe_dump(redact(value), sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            return
    temp = path.with_suffix(path.suffix + ".clean")
    # Replace credentials in JSON string values without editing numeric metrics or keys.
    quoted = path.suffix in {".json", ".jsonl"}
    with path.open("rb") as source, temp.open("xb") as out:
        for line in source:
            for secret in hidden:
                if quoted:
                    line = line.replace(json.dumps(secret).encode(), b'"***"')
                    line = line.replace(
                        json.dumps("Bearer " + secret).encode(), b'"Bearer ***"'
                    )
                else:
                    line = line.replace(secret.encode(), b"***")
            out.write(line)
    os.replace(temp, path)


def write_report(root, name, data, fmt):
    path = root / f"{name}.{fmt}"
    if fmt == "yaml":
        path.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
    else:
        write_json(path, data)
    return path


def remove_details(folder):
    for pattern in ('*per_request_lifecycle_metrics.json', '*per_session_lifecycle_metrics.json',
                    '*raw_time_series*.json'):
        for item in folder.glob(pattern):
            item.unlink()
