from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MANIFEST_NAME = "archive-manifest.json"


@dataclass(frozen=True)
class ArchiveFile:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ArchiveManifest:
    schema_version: int
    created_at: str
    source_directory: str
    files: tuple[ArchiveFile, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, "created_at": self.created_at, "source_directory": self.source_directory, "files": [asdict(item) for item in self.files]}


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest(directory: Path) -> ArchiveManifest:
    files = []
    for path in sorted(item for item in directory.rglob("*") if item.is_file() and item.name != MANIFEST_NAME):
        files.append(ArchiveFile(path.relative_to(directory).as_posix(), path.stat().st_size, _digest(path)))
    return ArchiveManifest(1, datetime.now(timezone.utc).isoformat(), str(directory.resolve()), tuple(files))


def _write_manifest(directory: Path, manifest: ArchiveManifest) -> Path:
    path = directory / MANIFEST_NAME
    path.write_text(json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def archive_results(source: str | Path, archive_path: str | Path | None = None) -> Path:
    directory = Path(source)
    if not directory.is_dir():
        raise ValueError(f"result directory does not exist: {directory}")
    manifest = _manifest(directory)
    manifest_path = _write_manifest(directory, manifest)
    destination = Path(archive_path) if archive_path else directory.with_suffix(".zip")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in directory.rglob("*") if item.is_file()):
            archive.write(path, path.relative_to(directory).as_posix())
    manifest_path.unlink(missing_ok=True)
    return destination


def _read_manifest_from_zip(archive_path: Path) -> tuple[ArchiveManifest, zipfile.ZipFile]:
    archive = zipfile.ZipFile(archive_path, "r")
    try:
        raw = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        manifest = ArchiveManifest(raw["schema_version"], raw["created_at"], raw["source_directory"], tuple(ArchiveFile(item["path"], item["size"], item["sha256"]) for item in raw["files"]))
    except (KeyError, TypeError, ValueError, json.JSONDecodeError, zipfile.BadZipFile):
        archive.close()
        raise ValueError(f"invalid archive manifest: {archive_path}")
    return manifest, archive


def verify_archive(archive_path: str | Path) -> tuple[bool, list[str]]:
    path = Path(archive_path)
    if not path.is_file():
        return False, [f"archive does not exist: {path}"]
    errors: list[str] = []
    try:
        manifest, archive = _read_manifest_from_zip(path)
    except (ValueError, zipfile.BadZipFile) as exc:
        return False, [str(exc)]
    try:
        names = set(archive.namelist())
        for item in manifest.files:
            if item.path not in names:
                errors.append(f"missing file: {item.path}")
                continue
            data = archive.read(item.path)
            if len(data) != item.size:
                errors.append(f"size mismatch: {item.path}")
            if hashlib.sha256(data).hexdigest() != item.sha256:
                errors.append(f"sha256 mismatch: {item.path}")
        expected = {item.path for item in manifest.files} | {MANIFEST_NAME}
        errors.extend(f"unexpected file: {name}" for name in sorted(names - expected) if not name.endswith("/"))
    finally:
        archive.close()
    return not errors, errors
