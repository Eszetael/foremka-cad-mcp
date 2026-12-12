"""Runtime cache of Foremka's live tool catalogue.

No vendor text is bundled with this project (see PLAN_V2 §0 D1). The first live
connection writes ``catalog-<version>.json`` under the platform cache directory
with mode 0600; later starts use it so clients still see the tools while
Foremka is not running.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .config import Settings
from .redact import redact_value

logger = logging.getLogger(__name__)

CACHE_GLOB = "catalog-*.json"
MAX_CACHE_BYTES = 8 * 1024 * 1024
SAFE_VERSION = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def cache_dir(settings: Settings) -> Path:
    return Path(settings.cache_dir)


def cache_path(settings: Settings, version: str) -> Path:
    safe = version if SAFE_VERSION.match(version) else "unknown"
    return cache_dir(settings) / f"catalog-{safe}.json"


def _load(path: Path) -> dict | None:
    try:
        if path.stat().st_size > MAX_CACHE_BYTES:
            logger.warning("ignoring oversized catalogue cache %s", path)
            return None
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("ignoring invalid catalogue cache %s", path)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        return None
    return data


def latest_cached(settings: Settings) -> dict | None:
    """Newest readable cache payload, or ``None``."""
    directory = cache_dir(settings)
    try:
        candidates = sorted(
            directory.glob(CACHE_GLOB), key=lambda path: path.stat().st_mtime, reverse=True
        )
    except OSError:
        return None
    for candidate in candidates:
        payload = _load(candidate)
        if payload is not None:
            payload.setdefault("version", candidate.stem.removeprefix("catalog-"))
            return payload
    return None


def load_cached(settings: Settings, version: str) -> dict | None:
    return _load(cache_path(settings, version))


def save_cached(settings: Settings, version: str, payload: dict[str, Any]) -> Path:
    """Write the cache atomically with mode 0600 and return its path."""
    directory = cache_dir(settings)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    path = cache_path(settings, version)
    body = json.dumps(redact_value(payload), ensure_ascii=False).encode("utf-8")
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(body)
    finally:
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path
