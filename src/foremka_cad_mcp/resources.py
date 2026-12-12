"""MCP resources: project snapshots, checkpoints, the Polish guide and references.

Resources never start Foremka.  When it is not running, reading returns an MCP
error with the standard not-running message.
"""

from __future__ import annotations

import base64
import json
import logging
from importlib import resources as package_resources
from typing import Any
from urllib.parse import urlsplit

from mcp import types
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.shared.exceptions import McpError

from .catalog import REFERENCE_LANGUAGES
from .late import LateResultMailbox
from .redact import redact
from .upstream import UpstreamError, UpstreamUnavailable, first_text, result_json

logger = logging.getLogger(__name__)

NOT_RUNNING_MESSAGE = (
    "Foremka CAD is not running. Call foremka_launch (or start Foremka yourself) and retry."
)

GUIDE_URI = "foremka://guide/pl"
REFERENCE_PREFIX = "foremka://reference/"


def guide_text() -> str:
    return (
        package_resources.files("foremka_cad_mcp")
        .joinpath("guide_pl.md")
        .read_text(encoding="utf-8")
    )


def list_resources() -> list[types.Resource]:
    return [
        types.Resource(
            uri="foremka://project/status",
            name="Project status",
            description="Live Foremka status: connected editor, project, bodies, version.",
            mimeType="application/json",
        ),
        types.Resource(
            uri="foremka://project/model",
            name="Project model script",
            description="The open project as a Foremka-language script.",
            mimeType="text/x-foremka-script",
        ),
        types.Resource(
            uri="foremka://project/history",
            name="Project history",
            description="The operation timeline of the open project.",
            mimeType="application/json",
        ),
        types.Resource(
            uri="foremka://project/views.png",
            name="Project views",
            description="Six labelled views of the open project as a PNG image.",
            mimeType="image/png",
        ),
        types.Resource(
            uri="foremka://checkpoints",
            name="Checkpoints",
            description="Local checkpoint store (newest first).",
            mimeType="application/json",
        ),
        types.Resource(
            uri=GUIDE_URI,
            name="Polish quick guide",
            description="How to drive Foremka CAD with this MCP server.",
            mimeType="text/markdown",
        ),
    ]


def list_resource_templates() -> list[types.ResourceTemplate]:
    return [
        types.ResourceTemplate(
            uriTemplate="foremka://reference/{language}",
            name="Foremka reference",
            description="Live scripting reference for a language (never cached on disk).",
            mimeType="text/markdown",
        )
    ]


_reference_cache: dict[str, str] = {}


def clear_reference_cache() -> None:
    _reference_cache.clear()


async def _call(ctx: Any, name: str, arguments: dict) -> dict:
    try:
        result = await ctx.upstream.call_tool(name, arguments)
    except UpstreamUnavailable as exc:
        raise McpError(types.ErrorData(code=types.INTERNAL_ERROR, message=NOT_RUNNING_MESSAGE)) from exc
    except UpstreamError as exc:
        raise McpError(types.ErrorData(code=types.INTERNAL_ERROR, message=redact(exc.message))) from exc
    if name == "status" and isinstance(getattr(ctx, "mailbox", None), LateResultMailbox):
        ctx.mailbox.absorb(result_json(result))
    return result


def _json_text(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _image_item(result: dict) -> dict | None:
    content = result.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, dict) and item.get("type") == "image":
            return item
    return None


async def read_resource(uri: str, ctx: Any, store: Any) -> list[ReadResourceContents]:
    text_uri = str(uri)
    parts = urlsplit(text_uri)
    key = (parts.netloc + parts.path).rstrip("/")

    if key == "project/status":
        result = await _call(ctx, "status", {})
        return [
            ReadResourceContents(content=_json_text(result_json(result)), mime_type="application/json")
        ]
    if key == "project/model":
        result = await _call(ctx, "read_model", {})
        payload = result_json(result)
        script = payload.get("script")
        if not isinstance(script, str):
            script = first_text(result) or ""
        return [
            ReadResourceContents(content=script, mime_type="text/x-foremka-script")
        ]
    if key == "project/history":
        result = await _call(ctx, "history", {"action": "list"})
        return [
            ReadResourceContents(content=_json_text(result_json(result)), mime_type="application/json")
        ]
    if key == "project/views.png":
        result = await _call(ctx, "views", {})
        item = _image_item(result)
        if item is None or not isinstance(item.get("data"), str):
            raise McpError(
                types.ErrorData(code=types.INTERNAL_ERROR, message="Foremka returned no views image")
            )
        data = base64.b64decode(item["data"])
        return [ReadResourceContents(content=data, mime_type="image/png")]
    if key == "checkpoints":
        return [
            ReadResourceContents(content=_json_text({"checkpoints": store.list(50)}), mime_type="application/json")
        ]
    if key == "guide/pl":
        return [ReadResourceContents(content=guide_text(), mime_type="text/markdown")]
    if text_uri.startswith(REFERENCE_PREFIX):
        language = text_uri[len(REFERENCE_PREFIX) :].strip("/")
        if language not in REFERENCE_LANGUAGES:
            raise McpError(
                types.ErrorData(
                    code=types.INVALID_PARAMS,
                    message=f"unknown reference language {language!r}",
                )
            )
        if language not in _reference_cache:
            result = await _call(ctx, "reference", {"language": language})
            _reference_cache[language] = first_text(result) or _json_text(result_json(result))
        return [
            ReadResourceContents(content=_reference_cache[language], mime_type="text/markdown")
        ]
    raise McpError(types.ErrorData(code=types.INVALID_PARAMS, message=f"unknown resource {text_uri}"))


def reference_languages() -> list[str]:
    return list(REFERENCE_LANGUAGES)
