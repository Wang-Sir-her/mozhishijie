"""Output paths, report files and ZIP creation."""

import hashlib
import json
import os
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

import yaml

from .config import SECRET, redact

MANIFEST_NAME = "archive-manifest.json"


def result_directory(config_path: Path, template: str, timestamp: str) -> Path:
    return config_path.resolve().parent / template.replace("{timestamp}", timestamp)


def write_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def digest(stream: BinaryIO, destination: BinaryIO | None = None) -> str:
    checksum = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        checksum.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return checksum.hexdigest()


def archive_results(source: str | Path, archive_path: str | Path | None = None) -> Path:
    directory = Path(source).resolve()
    if not directory.is_dir():
        raise ValueError(f"result directory does not exist: {directory}")
    destination = (
        Path(archive_path)
        if archive_path
        else directory.with_name(directory.name + ".zip")
    )
    if destination.resolve().is_relative_to(directory):
        raise ValueError("archive destination must be outside the result directory")
    if (directory / MANIFEST_NAME).exists():
        raise ValueError(f"{MANIFEST_NAME} is reserved for the archive")

    destination.parent.mkdir(parents=True, exist_ok=True)
    files = []
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / "results.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(directory.rglob("*")):
                if path.is_symlink():
                    raise ValueError(f"cannot archive symlink: {path}")
                if not path.is_file():
                    continue
                name = path.relative_to(directory).as_posix()
                with (
                    path.open("rb") as src,
                    archive.open(name, "w", force_zip64=True) as dst,
                ):
                    checksum = digest(src, dst)
                files.append(
                    {
                        "path": name,
                        "size": archive.getinfo(name).file_size,
                        "sha256": checksum,
                    }
                )
            manifest = {
                "schema_version": 1,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "source_directory": str(directory),
                "files": files,
            }
            archive.writestr(
                MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2)
            )
        os.replace(staged, destination)
    return destination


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
