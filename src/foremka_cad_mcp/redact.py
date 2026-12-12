"""Secret redaction helpers.

Foremka's local MCP token looks like ``fml_<base64url>``.  It must never reach a
log line, a tool result, or a commit, so every externally visible string is
passed through :func:`redact`.
"""

from __future__ import annotations

import re
from typing import Any

TOKEN_RE = re.compile(r"fml_[A-Za-z0-9_\-]+")


def redact(text: str) -> str:
    """Replace every ``fml_…`` token in *text* with ``fml_***``."""
    return TOKEN_RE.sub("fml_***", text)


def redact_value(value: Any) -> Any:
    """Recursively redact strings inside JSON-like structures.

    Tool error payloads carry nested dictionaries (``ui_state``, ``endpoint``,
    ...), so a top-level string replacement is not enough.  Keys are left alone:
    tokens never appear as keys, and rewriting them would break result shapes.
    """
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    return value
