"""Human confirmation through MCP elicitation (protocol 2025-06-18).

The agent should not have to know when to pass ``discard``/``force``/``overwrite``.
When the client supports elicitation the *user* gets a native Polish question;
otherwise the caller falls back to the v1 flags.

``confirm()`` returns ``True`` (accepted), ``False`` (declined) or ``None`` (the
client cannot elicit, or the user cancelled).
"""

from __future__ import annotations

import logging
from typing import Any

from mcp import types
from mcp.server.lowlevel.server import request_ctx

logger = logging.getLogger(__name__)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "potwierdz": {
            "type": "boolean",
            "title": "Potwierdzam",
            "description": "Tak, wykonaj tę operację.",
        }
    },
    "required": ["potwierdz"],
}


def _current_session():
    try:
        return request_ctx.get().session
    except LookupError:
        return None


def client_supports_elicitation() -> bool:
    session = _current_session()
    if session is None:
        return False
    try:
        return session.check_client_capability(
            types.ClientCapabilities(elicitation=types.ElicitationCapability())
        )
    except Exception:  # pragma: no cover - defensive against SDK drift
        logger.debug("could not check client elicitation capability", exc_info=True)
        return False


async def confirm(ctx: object | None, message_pl: str) -> bool | None:
    """Ask the user to confirm an action; ``None`` when elicitation is unavailable."""
    session = _current_session()
    if session is None or not client_supports_elicitation():
        return None
    try:
        result = await session.elicit_form(
            message=message_pl,
            requestedSchema=SCHEMA,
            related_request_id=getattr(request_ctx.get(), "request_id", None),
        )
    except Exception:
        logger.warning("elicitation failed", exc_info=True)
        return None
    if result.action == "accept":
        content = result.content or {}
        return bool(content.get("potwierdz", True))
    if result.action == "decline":
        return False
    return None
