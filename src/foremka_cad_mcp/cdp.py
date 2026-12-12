"""Optional Chrome DevTools Protocol helpers for camera zoom.

Foremka 0.4.35 has no camera API that accepts a zoom factor: its ``view``
commands fit or jump to standard views, but do not zoom by an amount.  The
only supported route for an arbitrary wheel zoom is Chromium's input event
dispatcher, which needs a remote-debugging port.  That port is opt-in through
``FOREMKA_CDP_PORT``; nothing here runs unless the user asked for it.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import struct
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

import httpx

CDP_TIMEOUT_S = 8.0
WHEEL_PIXELS_PER_NOTCH = 120
ZOOM_PER_NOTCH = 1.10


class CdpError(Exception):
    """DevTools discovery or WebSocket failure."""

    code = "cdp_unavailable"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def notches_for_zoom(factor: float) -> int:
    """Whole wheel notches for a zoom factor (>1 zooms in, <1 zooms out)."""
    if not math.isfinite(factor) or factor <= 0:
        raise CdpError("zoom factor must be a positive finite number")
    notches = round(math.log(factor) / math.log(ZOOM_PER_NOTCH))
    if notches == 0:
        notches = 1 if factor >= 1 else -1
    return max(-40, min(40, notches))


def resolve_port(port: int | None, user_data_dir: Path) -> int | None:
    """Resolve an ephemeral (0) debugging port from Chromium's DevToolsActivePort file."""
    if port is None or port != 0:
        return port
    try:
        first = (user_data_dir / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0]
        resolved = int(first.strip())
    except (OSError, ValueError, IndexError) as exc:
        raise CdpError("Foremka did not report its ephemeral DevTools port") from exc
    return resolved if 0 < resolved < 65536 else None


async def page_websocket(port: int) -> str:
    """Find the editor page target and return its WebSocket URL."""
    url = f"http://127.0.0.1:{port}/json/list"
    try:
        async with httpx.AsyncClient(timeout=CDP_TIMEOUT_S, trust_env=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            targets = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CdpError(f"cannot read the DevTools target list on port {port}: {exc}") from exc
    pages = [
        target
        for target in targets
        if isinstance(target, dict)
        and target.get("type") == "page"
        and isinstance(target.get("webSocketDebuggerUrl"), str)
    ]
    preferred = next(
        (target for target in pages if "/editor" in str(target.get("url", ""))),
        pages[0] if pages else None,
    )
    if preferred is None:
        raise CdpError("Foremka has no DevTools page target")
    return str(preferred["webSocketDebuggerUrl"])


def _encode_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack(">H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack(">Q", length))
    mask = os.urandom(4)
    header.extend(mask)
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return bytes(header) + masked


async def _read_exact(reader: asyncio.StreamReader, length: int) -> bytes:
    return await reader.readexactly(length)


async def _read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    first, second = await _read_exact(reader, 2)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack(">H", await _read_exact(reader, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", await _read_exact(reader, 8))[0]
    mask = await _read_exact(reader, 4) if masked else b""
    payload = await _read_exact(reader, length)
    if masked:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return opcode, payload


class CdpConnection:
    """One short-lived WebSocket connection to the editor page."""

    def __init__(self, websocket_url: str) -> None:
        self.websocket_url = websocket_url
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self._next_id = 0

    async def __aenter__(self) -> Self:
        parts = urlsplit(self.websocket_url)
        if parts.scheme != "ws" or parts.hostname is None or parts.port is None:
            raise CdpError(f"unsupported DevTools WebSocket URL: {self.websocket_url}")
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        try:
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(parts.hostname, parts.port), CDP_TIMEOUT_S
            )
        except OSError as exc:
            raise CdpError(f"cannot open the DevTools socket: {exc}") from exc
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parts.hostname}:{parts.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.writer.write(request.encode("ascii"))
        await self.writer.drain()
        try:
            head = await asyncio.wait_for(
                self.reader.readuntil(b"\r\n\r\n"), CDP_TIMEOUT_S
            )
        except (asyncio.IncompleteReadError, TimeoutError) as exc:
            await self.aclose()
            raise CdpError("the DevTools WebSocket handshake timed out") from exc
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            await self.aclose()
            raise CdpError("the DevTools WebSocket handshake was refused")
        return self

    async def command(self, method: str, params: dict | None = None) -> dict:
        if self.reader is None or self.writer is None:
            raise CdpError("the DevTools connection is closed")
        self._next_id += 1
        message_id = self._next_id
        body = {"id": message_id, "method": method}
        if params:
            body["params"] = params
        self.writer.write(_encode_frame(json.dumps(body).encode("utf-8")))
        await self.writer.drain()
        deadline = asyncio.get_running_loop().time() + CDP_TIMEOUT_S
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise CdpError(f"DevTools did not answer {method} in time")
            try:
                opcode, payload = await asyncio.wait_for(_read_frame(self.reader), remaining)
            except (asyncio.IncompleteReadError, TimeoutError) as exc:
                raise CdpError(f"DevTools closed the socket during {method}") from exc
            if opcode == 0x9:  # ping
                self.writer.write(_encode_frame(payload, opcode=0xA))
                await self.writer.drain()
                continue
            if opcode == 0x8:  # close
                raise CdpError("DevTools closed the connection")
            if opcode not in (0x1, 0x2):
                continue
            try:
                data = json.loads(payload)
            except ValueError:
                continue
            if data.get("id") != message_id:
                continue
            error = data.get("error")
            if isinstance(error, dict):
                raise CdpError(str(error.get("message") or f"{method} failed"))
            result = data.get("result")
            return result if isinstance(result, dict) else {}

    async def aclose(self) -> None:
        writer, self.writer = self.writer, None
        self.reader = None
        if writer is None:
            return
        try:
            writer.write(_encode_frame(b"", opcode=0x8))
            await writer.drain()
        except (OSError, RuntimeError):
            pass
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()


async def _viewport_centre(connection: CdpConnection) -> tuple[float, float]:
    result = await connection.command(
        "Runtime.evaluate",
        {
            "expression": "[window.innerWidth || 1280, window.innerHeight || 720]",
            "returnByValue": True,
        },
    )
    value = result.get("result", {}).get("value")
    if isinstance(value, list) and len(value) == 2:
        try:
            return float(value[0]) / 2.0, float(value[1]) / 2.0
        except (TypeError, ValueError):
            pass
    return 640.0, 360.0


async def dispatch_wheel(port: int, delta_y: float) -> None:
    """Send one mouse-wheel event to the centre of the editor page."""
    websocket_url = await page_websocket(port)
    async with CdpConnection(websocket_url) as connection:
        x, y = await _viewport_centre(connection)
        await connection.command(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": x,
                "y": y,
                "deltaX": 0,
                "deltaY": delta_y,
                "modifiers": 0,
                "pointerType": "mouse",
            },
        )


async def zoom(port: int, factor: float) -> int:
    """Zoom the 3D view by a factor; return the number of wheel notches used."""
    notches = notches_for_zoom(factor)
    await dispatch_wheel(port, -WHEEL_PIXELS_PER_NOTCH * notches)
    return notches


__all__ = [
    "CdpConnection",
    "CdpError",
    "dispatch_wheel",
    "notches_for_zoom",
    "page_websocket",
    "resolve_port",
    "zoom",
]
