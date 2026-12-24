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

import zlib

MANIFEST_NAME = "archive-manifest.json"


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
        if (
            not isinstance(name, str)
            or name in expected
            or "\\" in name
            or ":" in name
            or any(p in {"", ".", ".."} for p in name.split("/"))
        ):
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
