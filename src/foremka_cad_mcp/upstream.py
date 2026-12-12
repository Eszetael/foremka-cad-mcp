"""Async client for Foremka's built-in local MCP server.

The upstream server is stateless JSON-RPC over ``POST /api/mcp`` (Bearer token),
answering with ``application/json`` or, for ``tools/call`` with an SSE ``Accept``,
``text/event-stream`` with keepalives and progress notifications.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from . import __version__
from .config import Settings
from .discovery import Endpoint, read_endpoint
from .redact import redact

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-06-18"

AUTH_MESSAGE = (
    "Foremka rejected the token in mcp-local.json; open Foremka → AI connection, or restart Foremka"
)


class UpstreamError(Exception):
    code = "foremka_error"

    def __init__(self, message: str = "") -> None:
        super().__init__(redact(message))
        self.message = redact(message)


class UpstreamUnavailable(UpstreamError):
    code = "foremka_not_running"


class UpstreamAuthError(UpstreamError):
    code = "foremka_auth_failed"


class UpstreamHTTPError(UpstreamError):
    code = "foremka_http_error"

    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = redact(message)


class UpstreamRPCError(UpstreamError):
    code = "foremka_rpc_error"

    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(message)
        self.rpc_code = code
        self.message = redact(message)


class UpstreamTimeout(UpstreamError):
    code = "foremka_timeout"


def first_text(result: dict) -> str | None:
    """Return the first ``text`` content item of an upstream ``tools/call`` result."""
    content = result.get("content") if isinstance(result, dict) else None
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    return text
    return None


def result_json(result: dict) -> dict:
    """Parse the JSON document Foremka puts in ``content[0].text``."""
    text = first_text(result)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class _Unauthorized(Exception):
    """Internal marker: the upstream answered 401."""


ProgressCallback = Callable[[dict], Awaitable[None]]


class UpstreamClient:
    def __init__(
        self,
        settings: Settings,
        *,
        client_name: str = "foremka-cad-mcp",
        client_version: str = __version__,
    ) -> None:
        self.settings = settings
        self.client_name = client_name
        self.client_version = client_version
        # trust_env=False: system proxies must never intercept loopback traffic.
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=2.0, read=120.0, write=30.0, pool=5.0),
            trust_env=False,
        )
        self._ids = itertools.count(1)
        self._initialized = False
        self._init_result: dict | None = None
        self.server_info: dict | None = None
        self.instructions: str | None = None
        self.protocol_version: str | None = None

    # ------------------------------------------------------------------ public

    async def aclose(self) -> None:
        await self._client.aclose()

    async def initialize(self) -> dict:
        """Return the (cached) upstream ``initialize`` result."""
        if self._init_result is not None:
            return self._init_result
        try:
            async with asyncio.timeout(self.settings.call_timeout_s):
                endpoint = self._endpoint_or_raise()
                await self._handshake(endpoint)
        except TimeoutError as exc:
            raise UpstreamTimeout(
                f"Foremka did not answer initialize within {self.settings.call_timeout_s:g} s"
            ) from exc
        except UpstreamUnavailable:
            self._init_result = None
            raise
        return self._init_result or {}

    async def list_tools(self) -> list[dict]:
        result = await self.request("tools/list", {})
        tools = result.get("tools") if isinstance(result, dict) else None
        return tools if isinstance(tools, list) else []

    async def call_tool(
        self,
        name: str,
        arguments: dict,
        *,
        progress_token: str | int | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> dict:
        params: dict[str, Any] = {"name": name, "arguments": arguments}
        if progress_token is not None:
            params["_meta"] = {"progressToken": progress_token}
        return await self.request("tools/call", params, stream=True, on_progress=on_progress)

    async def request(
        self,
        method: str,
        params: dict | None = None,
        *,
        stream: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> dict:
        """Send one JSON-RPC request and return its ``result`` object."""
        try:
            async with asyncio.timeout(self.settings.call_timeout_s):
                return await self._request(method, params, stream=stream, on_progress=on_progress)
        except TimeoutError as exc:
            raise UpstreamTimeout(
                f"Foremka did not answer {method} within {self.settings.call_timeout_s:g} s"
            ) from exc

    # ---------------------------------------------------------------- internals

    def _endpoint_or_raise(self) -> Endpoint:
        endpoint = read_endpoint(self.settings)
        if endpoint is None:
            self._initialized = False
            self._init_result = None
            raise UpstreamUnavailable(
                "Foremka CAD is not running: no mcp-local.json with a valid port and token. "
                "Call foremka_launch (or start Foremka yourself) and retry."
            )
        return endpoint

    async def _request(
        self,
        method: str,
        params: dict | None,
        *,
        stream: bool,
        on_progress: ProgressCallback | None,
    ) -> dict:
        endpoint = self._endpoint_or_raise()
        if not self._initialized:
            endpoint = await self._handshake(endpoint)
        return await self._send_with_auth_retry(
            endpoint, method, params, stream=stream, on_progress=on_progress
        )

    async def _handshake(self, endpoint: Endpoint) -> Endpoint:
        init_params = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": self.client_name, "version": self.client_version},
        }
        try:
            result = await self._post(endpoint, "initialize", init_params)
        except _Unauthorized:
            endpoint = self._endpoint_or_raise()
            try:
                result = await self._post(endpoint, "initialize", init_params)
            except _Unauthorized as exc:
                raise UpstreamAuthError(AUTH_MESSAGE) from exc
        if isinstance(result, dict):
            server_info = result.get("serverInfo")
            self.server_info = server_info if isinstance(server_info, dict) else None
            instructions = result.get("instructions")
            self.instructions = instructions if isinstance(instructions, str) else None
            protocol = result.get("protocolVersion")
            self.protocol_version = protocol if isinstance(protocol, str) else None
            self._init_result = result
        try:
            await self._post(endpoint, "notifications/initialized", None)
        except _Unauthorized:
            # The token may have rotated between the two requests; retry once.
            endpoint = self._endpoint_or_raise()
            try:
                await self._post(endpoint, "notifications/initialized", None)
            except _Unauthorized as exc:
                raise UpstreamAuthError(AUTH_MESSAGE) from exc
        self._initialized = True
        return endpoint

    async def _send_with_auth_retry(
        self,
        endpoint: Endpoint,
        method: str,
        params: dict | None,
        *,
        stream: bool,
        on_progress: ProgressCallback | None,
    ) -> dict:
        try:
            return await self._post(endpoint, method, params, stream=stream, on_progress=on_progress)
        except _Unauthorized:
            endpoint = self._endpoint_or_raise()
            try:
                return await self._post(endpoint, method, params, stream=stream, on_progress=on_progress)
            except _Unauthorized as exc:
                raise UpstreamAuthError(AUTH_MESSAGE) from exc

    def _headers(self, endpoint: Endpoint) -> dict[str, str]:
        # No Origin header: the upstream rejects foreign origins and does not need one.
        return {
            "Authorization": f"Bearer {endpoint.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }

    def _build_payload(self, method: str, params: dict | None) -> tuple[dict, int | None]:
        notification = method.startswith("notifications/")
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        request_id: int | None = None
        if not notification:
            request_id = next(self._ids)
            payload["id"] = request_id
        if params is not None:
            payload["params"] = params
        return payload, request_id

    async def _post(
        self,
        endpoint: Endpoint,
        method: str,
        params: dict | None,
        *,
        stream: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> dict:
        payload, request_id = self._build_payload(method, params)
        headers = self._headers(endpoint)
        try:
            if stream:
                async with self._client.stream(
                    "POST", endpoint.url, json=payload, headers=headers
                ) as response:
                    return await self._handle_response(response, request_id, on_progress)
            response = await self._client.post(endpoint.url, json=payload, headers=headers)
            try:
                return await self._handle_response(response, request_id, on_progress)
            finally:
                await response.aclose()
        except httpx.ConnectTimeout as exc:
            self._initialized = False
            raise UpstreamUnavailable(
                f"Foremka did not accept a connection at {endpoint.url} ({redact(str(exc))})"
            ) from exc
        except httpx.TimeoutException as exc:
            raise UpstreamTimeout(f"Foremka timed out on {method}: {redact(str(exc))}") from exc
        except httpx.TransportError as exc:
            self._initialized = False
            raise UpstreamUnavailable(f"cannot reach Foremka at {endpoint.url}: {redact(str(exc))}") from exc

    async def _handle_response(
        self,
        response: httpx.Response,
        request_id: int | None,
        on_progress: ProgressCallback | None,
    ) -> dict:
        if response.status_code == 401:
            raise _Unauthorized()
        if response.status_code == 202 and request_id is None:
            await response.aread()
            return {}
        if response.status_code >= 400:
            raw = await response.aread()
            raise UpstreamHTTPError(response.status_code, self._error_text(response, raw))
        if request_id is None:
            await response.aread()
            return {}
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            return await self._consume_sse(response, request_id, on_progress)
        return self._parse_json_bytes(await response.aread(), request_id)

    @staticmethod
    def _error_text(response: httpx.Response, raw: bytes) -> str:
        text = raw.decode("utf-8", "replace").strip()
        try:
            data = json.loads(text)
        except ValueError:
            return redact(text[:300])
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict) and error.get("message"):
                return redact(str(error["message"]))
            if isinstance(error, str):
                return redact(error)
        return redact(text[:300])

    def _parse_json_bytes(self, raw: bytes, request_id: int | None = None) -> dict:
        text = raw.decode("utf-8", "replace")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise UpstreamHTTPError(200, f"invalid JSON from Foremka: {redact(text[:300])}") from exc
        return self._result_from_message(data, request_id)

    def _result_from_message(self, data: Any, request_id: int | None = None) -> dict:
        if isinstance(data, list):
            # Batched JSON-RPC; pick the answer to our id if it is there.
            for item in data:
                if isinstance(item, dict) and item.get("id") == request_id:
                    return self._result_from_message(item)
            raise UpstreamHTTPError(200, "Foremka answered without our request id")
        if not isinstance(data, dict):
            raise UpstreamHTTPError(200, "Foremka answered with a non-object JSON body")
        error = data.get("error")
        if error:
            if isinstance(error, dict):
                code = error.get("code", -32603)
                try:
                    code = int(code)
                except (TypeError, ValueError):
                    code = -32603
                raise UpstreamRPCError(code, str(error.get("message", "")))
            raise UpstreamRPCError(-32603, str(error))
        result = data.get("result")
        return result if isinstance(result, dict) else {}

    async def _consume_sse(
        self,
        response: httpx.Response,
        request_id: int,
        on_progress: ProgressCallback | None,
    ) -> dict:
        buffer: list[str] = []
        async for line in response.aiter_lines():
            if line.startswith(":"):
                continue
            if line.strip() == "":
                if buffer:
                    event = "\n".join(buffer)
                    buffer.clear()
                    result = await self._handle_event(event, request_id, on_progress)
                    if result is not None:
                        return result
                continue
            if line.startswith("data:"):
                chunk = line[5:]
                chunk = chunk.removeprefix(" ")
                buffer.append(chunk)
            # event:/id:/retry: lines carry no payload for us.
        if buffer:
            result = await self._handle_event("\n".join(buffer), request_id, on_progress)
            if result is not None:
                return result
        raise UpstreamHTTPError(200, "stream ended without a result")

    async def _handle_event(
        self, event: str, request_id: int, on_progress: ProgressCallback | None
    ) -> dict | None:
        try:
            data = json.loads(event)
        except ValueError as exc:
            raise UpstreamHTTPError(200, f"invalid JSON event from Foremka: {redact(event[:300])}") from exc
        if not isinstance(data, dict):
            return None
        if data.get("method") == "notifications/progress":
            params = data.get("params")
            if on_progress is not None and isinstance(params, dict):
                await on_progress(params)
            return None
        if data.get("id") == request_id:
            return self._result_from_message(data, request_id)
        return None
