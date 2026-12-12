"""Small helpers for MCP logging notifications and list-changed notifications."""

from __future__ import annotations

import logging

from mcp import types
from mcp.server.lowlevel.server import request_ctx

from .redact import redact

logger = logging.getLogger(__name__)


def _session():
    try:
        return request_ctx.get().session
    except LookupError:
        return None


async def log(message: str, level: types.LoggingLevel = "info") -> None:
    """Send ``notifications/message`` to the current client, if any."""
    safe = redact(message)
    session = _session()
    if session is None:
        logger.log(getattr(logging, level.upper(), logging.INFO), "%s", safe)
        return
    try:
        await session.send_log_message(level=level, data=safe, logger="foremka-cad-mcp")
    except Exception:  # pragma: no cover - logging must never break a tool
        logger.debug("could not send log notification", exc_info=True)


async def resources_changed() -> None:
    session = _session()
    if session is None:
        return
    try:
        await session.send_resource_list_changed()
    except Exception:  # pragma: no cover
        logger.debug("could not send resource list changed", exc_info=True)
