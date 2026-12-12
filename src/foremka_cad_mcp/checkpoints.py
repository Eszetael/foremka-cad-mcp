"""Checkpoint store: timestamped ``.fmk`` copies of the open project.

A checkpoint is only a copy written with ``save_project{path}``; it never changes
the document or its save target. The store owns the files it creates (matched by
name pattern) and never deletes anything else.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

from .fmk import FmkError, inspect_fmk

NAME_RE = re.compile(r"^(?P<ts>\d{8}T\d{6}Z)-(?P<slug>[a-z0-9-]+)\.fmk$")
SLUG_RE = re.compile(r"[^a-z0-9]+")
PL_FOLD = str.maketrans(
    {
        "ą": "a",
        "ć": "c",
        "ę": "e",
        "ł": "l",
        "ń": "n",
        "ó": "o",
        "ś": "s",
        "ź": "z",
        "ż": "z",
    }
)
MAX_LABEL = 60
DEFAULT_LABEL = "punkt"


class CheckpointError(Exception):
    def __init__(self, code: str, message: str, **extra: object) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


def slugify(label: str | None) -> str:
    raw = (label or "").strip().lower().translate(PL_FOLD)
    slug = SLUG_RE.sub("-", raw).strip("-")
    return (slug or DEFAULT_LABEL)[:MAX_LABEL].strip("-") or DEFAULT_LABEL


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _timestamp(now: datetime | None) -> str:
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _created_at(name: str) -> str:
    match = NAME_RE.match(name)
    if not match:
        return ""
    stamp = datetime.strptime(match.group("ts"), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return stamp.isoformat().replace("+00:00", "Z")


class CheckpointStore:
    def __init__(self, directory: Path, keep: int = 30) -> None:
        self.directory = Path(directory)
        self.keep = max(1, int(keep))

    # ------------------------------------------------------------------ paths

    def ensure(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            self.directory.chmod(0o700)
        except OSError:
            pass
        return self.directory

    def path_for(self, label: str | None = None, now: datetime | None = None) -> Path:
        return self.ensure() / f"{_timestamp(now)}-{slugify(label)}.fmk"

    def restored_path(self, checkpoint_id: str, now: datetime | None = None) -> Path:
        directory = self.ensure() / "restored"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"{checkpoint_id}-{_timestamp(now)}.fmk"

    def secure(self, path: Path) -> None:
        try:
            path.chmod(0o600)
        except OSError:
            pass

    # ---------------------------------------------------------------- records

    def record(self, path: Path) -> dict:
        path = Path(path)
        try:
            size = path.stat().st_size
            digest = sha256_file(path)
        except OSError as exc:
            raise CheckpointError("checkpoint_not_found", f"cannot read {path}: {exc}") from exc
        entry: dict = {
            "id": path.name.removesuffix(".fmk"),
            "path": str(path.resolve()),
            "bytes": size,
            "sha256": digest,
            "created_at": _created_at(path.name),
            "label": slugify(NAME_RE.match(path.name).group("slug")) if NAME_RE.match(path.name) else path.stem,
            "project": None,
            "counts": {},
        }
        try:
            summary = inspect_fmk(path)
        except FmkError as exc:
            entry["error"] = exc.code
            entry["message"] = exc.message
            return entry
        entry["project"] = summary.get("project")
        entry["counts"] = {
            "features": summary["counts"]["features"],
            "bodies": summary["counts"]["bodies"],
            "parameters": summary["counts"]["parameters"],
        }
        return entry

    def list(self, limit: int = 20) -> list[dict]:
        self.ensure()
        try:
            paths = sorted(
                (
                    path
                    for path in self.directory.iterdir()
                    if path.is_file() and NAME_RE.match(path.name)
                ),
                key=lambda path: path.name,
                reverse=True,
            )
        except OSError:
            return []
        return [self.record(path) for path in paths[: max(1, limit)]]

    def resolve(self, reference: str) -> Path:
        text = (reference or "").strip()
        if not text:
            raise CheckpointError("checkpoint_not_found", "checkpoint is required")
        candidate = Path(text).expanduser()
        if candidate.is_absolute():
            if candidate.is_file():
                return candidate
            raise CheckpointError("checkpoint_not_found", f"no checkpoint at {candidate}")
        if (
            "/" in text
            or "\\" in text
            or text in (".", "..")
            or ".." in Path(text).parts
        ):
            raise CheckpointError("checkpoint_not_found", f"invalid checkpoint id {text!r}")
        base = self.directory.resolve()
        for name in (text, f"{text}.fmk"):
            path = self.directory / name
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved.parent != base or not resolved.is_file():
                continue
            return path
        raise CheckpointError("checkpoint_not_found", f"no checkpoint {text!r} in {self.directory}")

    def prune(self) -> list[str]:
        """Delete the oldest checkpoints beyond ``keep``; return removed ids."""
        self.ensure()
        try:
            paths = sorted(
                (
                    path
                    for path in self.directory.iterdir()
                    if path.is_file() and NAME_RE.match(path.name)
                ),
                key=lambda path: path.name,
            )
        except OSError:
            return []
        removed: list[str] = []
        for path in paths[: max(0, len(paths) - self.keep)]:
            try:
                path.unlink()
                removed.append(path.name.removesuffix(".fmk"))
            except OSError:
                continue
        return removed
