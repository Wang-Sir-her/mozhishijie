"""Validate benchmark output and archived files independently of CLI output."""

import json
import zipfile
import zlib
from pathlib import Path

from .artifacts import MANIFEST_NAME, digest


def validate_summary(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        count = data["successes"]["count"]
    except (OSError, ValueError, KeyError, TypeError):
        return f"missing or invalid performance summary: {path.name}"
    if type(count) is not int or count <= 0:
        return "performance summary has no successful requests"
    return None


def _verify_files(archive: zipfile.ZipFile) -> list[str]:
    names = set(archive.namelist())
    if len(names) != len(archive.infolist()):
        return ["duplicate archive entries"]
    manifest = json.loads(archive.read(MANIFEST_NAME))
    if manifest["schema_version"] != 1 or not isinstance(manifest["files"], list):
        return ["invalid archive manifest"]
    expected = {MANIFEST_NAME}
    errors = []
    for entry in manifest["files"]:
        name = entry["path"]
        if not isinstance(name, str) or name in expected:
            return ["invalid or duplicate manifest entry"]
        expected.add(name)
        if name not in names:
            errors.append(f"missing file: {name}")
            continue
        if archive.getinfo(name).file_size != entry["size"]:
            errors.append(f"size mismatch: {name}")
        with archive.open(name) as stream:
            if digest(stream) != entry["sha256"]:
                errors.append(f"sha256 mismatch: {name}")
    errors.extend(
        f"unexpected file: {name}"
        for name in sorted(names - expected)
        if not name.endswith("/")
    )
    return errors


def verify_archive(archive_path: str | Path) -> tuple[bool, list[str]]:
    try:
        with zipfile.ZipFile(archive_path) as archive:
            errors = _verify_files(archive)
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        zipfile.BadZipFile,
        RuntimeError,
        zlib.error,
        EOFError,
    ) as exc:
        return False, [f"invalid archive or manifest: {exc}"]
    return not errors, errors
