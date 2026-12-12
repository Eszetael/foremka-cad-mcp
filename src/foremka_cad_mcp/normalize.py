"""Narrow ``isError`` normalisation for upstream tool results.

Foremka signals most failures with ``result.isError`` but some tools only return
``{"ok": false, …}`` or a bare ``{"error": "…"}``.  ``stillRunning`` is also
``ok: false`` but is **not** a failure, so it is explicitly excluded.  The text
is never rewritten.
"""

from __future__ import annotations

import json
from typing import Any

from .upstream import first_text


def _payload(result: dict) -> dict | None:
    text = first_text(result)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def normalize_is_error(result: dict) -> bool:
    """Return the effective ``isError`` flag for an upstream result."""
    if "isError" in result:
        return bool(result["isError"])
    data = _payload(result)
    if data is None:
        return False
    if data.get("stillRunning"):
        return False
    if set(data) == {"error"}:
        return True
    return data.get("ok") is False


def tool_error_code(result: dict) -> Any:
    """Best-effort error code from a normalised upstream failure (for logging)."""
    data = _payload(result)
    if not data:
        return None
    return data.get("error")
