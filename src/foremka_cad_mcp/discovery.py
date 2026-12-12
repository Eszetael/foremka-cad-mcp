"""Endpoint discovery for Foremka's built-in local MCP server.

The backend writes ``<userData>/mcp-local.json`` with ``{"port": …, "token": "fml_…"}``
(0600, atomically).  The file is tiny, so it is re-read on every call: that is how
token rotation and port drift are handled.
"""

from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from .config import Settings

SETTINGS_FILE = "mcp-local.json"
DEFAULT_PORT = 47616
MCP_PATH = "/api/mcp"
TOKEN_PREFIX = "fml_"
MIN_TOKEN_LENGTH = 40


@dataclass(frozen=True)
class Endpoint:
    url: str
    token: str
    port: int
    source: Literal["env", "file"]


class DiscoveryError(ValueError):
    """The explicitly configured endpoint (``FOREMKA_MCP_URL``) is malformed."""


def settings_file(settings: Settings) -> Path:
    return Path(settings.user_data_dir) / SETTINGS_FILE


def _valid_port(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if 1024 <= value <= 65535:
        return value
    return None


def _valid_token(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if value.startswith(TOKEN_PREFIX) and len(value) >= MIN_TOKEN_LENGTH:
        return value
    return None


def _read_file_pair(settings: Settings) -> tuple[int, str] | None:
    try:
        raw = settings_file(settings).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    port = _valid_port(data.get("port"))
    token = _valid_token(data.get("token"))
    if port is None or token is None:
        return None
    return port, token


def _port_from_url(url: str) -> int | None:
    try:
        parts = urlsplit(url)
        url_port = parts.port
    except ValueError as exc:
        # urlsplit() itself raises on some malformed IPv6 literals; .port raises on
        # values such as http://127.0.0.1:abc/api/mcp.
        raise DiscoveryError(f"invalid Foremka endpoint URL {url!r}: {exc}") from exc
    if url_port is not None:
        return _valid_port(url_port)
    if parts.scheme in ("http", "https"):
        return 443 if parts.scheme == "https" else 80
    return None


def read_endpoint(settings: Settings) -> Endpoint | None:
    """Resolve the current endpoint, or ``None`` when it cannot be determined.

    A malformed ``FOREMKA_MCP_URL`` is reported as ``DiscoveryError`` and also
    treated as "no endpoint" here: a bad override must never crash a tool call.
    """
    try:
        url_port = _port_from_url(settings.mcp_url) if settings.mcp_url is not None else None
    except DiscoveryError:
        return None
    file_pair = _read_file_pair(settings)
    file_port, file_token = file_pair if file_pair is not None else (None, None)

    url = settings.mcp_url
    token = settings.mcp_token or file_token
    port = file_port

    if url is not None:
        if url_port is not None:
            port = url_port
        elif port is None:
            port = DEFAULT_PORT
    elif port is not None:
        url = f"http://127.0.0.1:{port}{MCP_PATH}"

    if url is None or token is None or port is None:
        return None

    source: Literal["env", "file"] = (
        "env" if settings.mcp_url is not None or settings.mcp_token is not None else "file"
    )
    return Endpoint(url=url, token=token, port=port, source=source)


def tcp_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
