"""Upstream tool catalogue: runtime cache, live refresh, names-only fallback.

Foremka's own tool descriptions are never bundled with this project (PLAN_V2 §0
D1). After the first live connection they are cached at runtime by
:mod:`catalog_cache`; before that the proxy exposes the tool *names* with a
minimal schema so clients can still see what will be available.
"""

from __future__ import annotations

import json
import logging
from typing import Literal

from mcp import types

from . import catalog_cache
from .config import Settings
from .redact import redact

logger = logging.getLogger(__name__)

LOCAL_PREFIX = "foremka_"

# Names of Foremka 0.4.35's built-in tools (facts, not vendor prose).
UPSTREAM_TOOL_NAMES: tuple[str, ...] = (
    "status",
    "reference",
    "run_script",
    "read_model",
    "views",
    "viewport",
    "measure",
    "inspect_body",
    "get_selection",
    "set_parameter",
    "delete_parameter",
    "save_project",
    "open_project",
    "undo_last_script",
    "stop_script",
    "workspace",
    "cam",
    "electronics",
    "simulation",
    "drawing",
    "furniture",
    "building",
    "history",
    "ui",
)

# Values accepted by the upstream ``reference`` tool's ``language`` argument.
REFERENCE_LANGUAGES: tuple[str, ...] = (
    "cadquery",
    "foremka",
    "addin",
    "cam",
    "electronics",
    "simulation",
    "drawing",
    "furniture",
    "building",
    "history",
    "ui",
)

PLACEHOLDER_DESCRIPTION = (
    "Foremka's built-in tool. Its full definition is cached from Foremka at runtime; "
    "start Foremka to load the live catalogue."
)

PLACEHOLDER_SCHEMA: dict = {"type": "object", "additionalProperties": True}


def _signature(tool: types.Tool) -> tuple[str, str, str | None]:
    schema = json.dumps(tool.inputSchema, sort_keys=True, ensure_ascii=False)
    return (tool.name, schema, tool.description)


def _convert_tools(raw_tools: list) -> list[types.Tool]:
    tools: list[types.Tool] = []
    for item in raw_tools:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str):
            continue
        if name.startswith(LOCAL_PREFIX):
            logger.warning("dropping upstream tool %r: name collides with local tools", redact(name))
            continue
        try:
            tools.append(types.Tool.model_validate(item))
        except Exception:  # pragma: no cover - defensive against upstream drift
            logger.warning(
                "dropping upstream tool %r: invalid definition", redact(name), exc_info=True
            )
    return tools


def placeholder_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name=name,
            title=name.replace("_", " ").title(),
            description=PLACEHOLDER_DESCRIPTION,
            inputSchema=dict(PLACEHOLDER_SCHEMA),
        )
        for name in UPSTREAM_TOOL_NAMES
    ]


class Catalog:
    def __init__(
        self,
        tools: list[types.Tool],
        instructions: str,
        source: Literal["cache", "live", "placeholder"] = "placeholder",
        version: str | None = None,
    ) -> None:
        self.tools = tools
        self.instructions = instructions
        self.source = source
        self.version = version

    @classmethod
    def placeholder(cls) -> Catalog:
        return cls(tools=placeholder_tools(), instructions="", source="placeholder")

    @classmethod
    def from_cache(cls, settings: Settings) -> Catalog:
        payload = catalog_cache.latest_cached(settings)
        if payload is None:
            return cls.placeholder()
        tools = _convert_tools(payload.get("tools") or [])
        if not tools:
            return cls.placeholder()
        instructions = payload.get("instructions")
        version = payload.get("version")
        return cls(
            tools=tools,
            instructions=instructions if isinstance(instructions, str) else "",
            source="cache",
            version=version if isinstance(version, str) else None,
        )

    @property
    def names(self) -> set[str]:
        return {tool.name for tool in self.tools}

    def get(self, name: str) -> types.Tool | None:
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None

    def update_from_live(self, tools: list[dict], instructions: str | None) -> bool:
        """Replace the catalogue with the live one; return True when it changed."""
        converted = _convert_tools(tools)
        changed = {_signature(tool) for tool in converted} != {
            _signature(tool) for tool in self.tools
        }
        self.tools = converted
        if instructions is not None and instructions != "":
            self.instructions = instructions
        self.source = "live"
        return changed

    def store(self, settings: Settings, version: str, raw_tools: list[dict]) -> str:
        """Persist the live catalogue with mode 0600 and record its version."""
        payload = {
            "version": version,
            "tools": raw_tools,
            "instructions": self.instructions,
        }
        path = catalog_cache.save_cached(settings, version, payload)
        self.version = version
        return str(path)
