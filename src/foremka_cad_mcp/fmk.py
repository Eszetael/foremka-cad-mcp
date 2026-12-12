"""Offline inspection of Foremka ``.fmk`` project archives.

An ``.fmk`` file is a ZIP archive with ``manifest.json`` (the document state),
``blobs/N.*`` geometry caches and ``integrity.json`` (SHA-256 of every member).
Inspection is strictly read-only: nothing is extracted to disk.

Every byte cap is enforced on the bytes actually decompressed, not only on the
sizes declared in the ZIP headers (those can lie).
"""

from __future__ import annotations

import hashlib
import json
import zipfile
import zlib
from pathlib import Path
from typing import Any

MAX_MEMBER_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_JSON_BYTES = 16 * 1024 * 1024
MANIFEST = "manifest.json"
INTEGRITY = "integrity.json"
BLOB_PREFIX = "blobs/"
HEAD_BYTES = 64
CHUNK = 1024 * 1024

# Errors a damaged or hostile ZIP member can raise while being read.
MEMBER_ERRORS = (
    KeyError,
    OSError,
    RuntimeError,
    ValueError,
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
)


class FmkError(Exception):
    def __init__(self, code: str = "invalid_fmk", message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class _Budget:
    """Tracks the bytes decompressed so far across the whole archive."""

    def __init__(self, limit: int = MAX_TOTAL_BYTES) -> None:
        self.limit = limit
        self.used = 0

    def consume(self, amount: int, name: str) -> None:
        self.used += amount
        if self.used > self.limit:
            raise FmkError(
                "invalid_fmk",
                f"the archive expands beyond {self.limit} bytes while reading {name!r}",
            )


def inspect_fmk(path: str | Path, max_features: int = 500) -> dict:
    """Return a JSON-ready summary of a ``.fmk`` file."""
    archive_path = Path(path)
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise FmkError(
            "invalid_fmk", f"{archive_path.name} is not a readable Foremka .fmk archive: {exc}"
        ) from exc

    with archive:
        try:
            return _summarise(archive, archive_path, max_features)
        except FmkError:
            raise
        except MEMBER_ERRORS as exc:
            raise FmkError("invalid_fmk", f"cannot read {archive_path.name}: {exc}") from exc


def _summarise(archive: zipfile.ZipFile, archive_path: Path, max_features: int) -> dict:
    infos = archive.infolist()
    names = {info.filename for info in infos}
    declared_total = 0
    for info in infos:
        if info.file_size > MAX_MEMBER_BYTES:
            raise FmkError(
                "invalid_fmk",
                f"archive member {info.filename!r} is larger than 256 MiB",
            )
        declared_total += info.file_size
    if declared_total > MAX_TOTAL_BYTES:
        raise FmkError("invalid_fmk", "the archive declares more than 1 GiB of contents")
    if MANIFEST not in names:
        raise FmkError("invalid_fmk", "manifest.json is missing from the archive")

    budget = _Budget()
    manifest_raw = _load_json(archive, MANIFEST, budget)
    if not isinstance(manifest_raw, dict):
        raise FmkError("invalid_fmk", "manifest.json is not a JSON object")
    manifest = manifest_raw

    document = _dict(manifest.get("document"))
    state = _dict(document.get("state"))

    features_raw = _list(state.get("features"))
    features = [_feature(item) for item in features_raw[: max(0, int(max_features))]]
    bodies = [_body(item) for item in _list(state.get("bodies"))]
    parameters = _list(state.get("parameters"))
    blobs = _blobs(archive, infos, budget)
    integrity = _integrity(archive, names, budget)

    return {
        "ok": True,
        "path": str(archive_path.resolve()),
        "fileFormatVersion": manifest.get("fileFormatVersion"),
        "schemaVersion": document.get("schemaVersion"),
        "documentId": (
            document.get("id")
            or document.get("documentId")
            or state.get("documentId")
            or manifest.get("documentId")
        ),
        "savedWith": (
            document.get("savedWith")
            or state.get("savedWith")
            or manifest.get("savedWith")
        ),
        "project": document.get("name") or document.get("title") or manifest.get("name"),
        "counts": {
            "features": len(features_raw),
            "bodies": len(bodies),
            "sketches": len(_list(state.get("sketches"))),
            "parameters": len(parameters),
            "materials": len(_list(state.get("materials"))),
            "components": len(_list(state.get("components"))),
        },
        "features": features,
        "features_truncated": len(features_raw) > len(features),
        "bodies": bodies,
        "parameters": [item for item in parameters if isinstance(item, dict)],
        "blobs": blobs,
        "integrity": integrity,
    }


def load_manifest(path: str | Path) -> dict:
    """Return the validated ``manifest.json`` object of an ``.fmk`` file."""
    archive_path = Path(path)
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise FmkError(
            "invalid_fmk", f"{archive_path.name} is not a readable Foremka .fmk archive: {exc}"
        ) from exc
    with archive:
        try:
            infos = archive.infolist()
            names = {info.filename for info in infos}
            if MANIFEST not in names:
                raise FmkError("invalid_fmk", "manifest.json is missing from the archive")
            budget = _Budget()
            manifest = _load_json(archive, MANIFEST, budget)
            if not isinstance(manifest, dict):
                raise FmkError("invalid_fmk", "manifest.json is not a JSON object")
            return manifest
        except FmkError:
            raise
        except MEMBER_ERRORS as exc:
            raise FmkError("invalid_fmk", f"cannot read {archive_path.name}: {exc}") from exc


def _read_member(archive: zipfile.ZipFile, name: str, limit: int, budget: _Budget) -> bytes:
    """Read a whole member, rejecting more than *limit* actual bytes."""
    try:
        with archive.open(name) as handle:
            data = handle.read(limit + 1)
    except MEMBER_ERRORS as exc:
        raise FmkError("invalid_fmk", f"cannot read {name!r}: {exc}") from exc
    if len(data) > limit:
        raise FmkError("invalid_fmk", f"{name!r} is larger than {limit} bytes")
    budget.consume(len(data), name)
    return data


def _read_head(archive: zipfile.ZipFile, name: str, budget: _Budget) -> bytes:
    try:
        with archive.open(name) as handle:
            head = handle.read(HEAD_BYTES)
    except MEMBER_ERRORS as exc:
        raise FmkError("invalid_fmk", f"cannot read {name!r}: {exc}") from exc
    budget.consume(len(head), name)
    return head


def _load_json(archive: zipfile.ZipFile, name: str, budget: _Budget) -> Any:
    raw = _read_member(archive, name, MAX_JSON_BYTES, budget)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise FmkError("invalid_fmk", f"{name} is not valid JSON: {exc}") from exc


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _feature(item: Any) -> dict:
    item = _dict(item)
    params = _dict(item.get("params"))
    return {
        "id": item.get("id"),
        "label": item.get("label"),
        "kind": item.get("kind") or params.get("kind") or item.get("type"),
        "suppressed": bool(item.get("suppressed", False)),
        "resultBodyId": item.get("resultBodyId"),
    }


def _body(item: Any) -> dict:
    item = _dict(item)
    return {
        "id": item.get("id"),
        "label": item.get("label"),
        "featureId": item.get("featureId"),
        "visible": bool(item.get("visible", True)),
        "consumedByFeatureId": item.get("consumedByFeatureId"),
    }


def _blobs(archive: zipfile.ZipFile, infos: list[zipfile.ZipInfo], budget: _Budget) -> list[dict]:
    blobs: list[dict] = []
    for info in infos:
        if not info.filename.startswith(BLOB_PREFIX) or info.is_dir():
            continue
        head = _read_head(archive, info.filename, budget)
        blobs.append(
            {
                "name": info.filename,
                "bytes": info.file_size,
                "kind": _blob_kind(head),
            }
        )
    return blobs


def _blob_kind(head: bytes) -> str:
    if head.startswith(b"glTF"):
        return "gltf"
    if b"CASCADE Topology" in head[:HEAD_BYTES]:
        return "brep_text"
    return "binary"


def _integrity(archive: zipfile.ZipFile, names: set[str], budget: _Budget) -> dict:
    if INTEGRITY not in names:
        return {
            "ok": False,
            "algorithm": None,
            "mismatches": [],
            "missing": [],
        }
    raw = _load_json(archive, INTEGRITY, budget)
    if not isinstance(raw, dict):
        raise FmkError("invalid_fmk", "integrity.json is not a JSON object")
    files = raw.get("files")
    if not isinstance(files, dict):
        raise FmkError("invalid_fmk", "integrity.json has no files object")
    mismatches: list[str] = []
    missing: list[str] = []
    for name, expected in files.items():
        if name not in names:
            missing.append(name)
            continue
        digest = _sha256_member(archive, name, budget)
        if not isinstance(expected, str) or digest != expected.lower():
            mismatches.append(name)
    return {
        "ok": not mismatches and not missing,
        "algorithm": raw.get("algorithm") or "SHA-256",
        "mismatches": mismatches,
        "missing": missing,
    }


def _sha256_member(archive: zipfile.ZipFile, name: str, budget: _Budget) -> str:
    digest = hashlib.sha256()
    total = 0
    try:
        with archive.open(name) as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_MEMBER_BYTES:
                    raise FmkError(
                        "invalid_fmk",
                        f"archive member {name!r} expands beyond 256 MiB",
                    )
                budget.consume(len(chunk), name)
                digest.update(chunk)
    except MEMBER_ERRORS as exc:
        raise FmkError("invalid_fmk", f"cannot hash {name!r}: {exc}") from exc
    return digest.hexdigest()
