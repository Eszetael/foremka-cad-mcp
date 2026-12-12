from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from conftest import make_settings
from fake_foremka import FakeForemka
from foremka_cad_mcp.upstream import (
    UpstreamAuthError,
    UpstreamClient,
    UpstreamHTTPError,
    UpstreamRPCError,
    UpstreamTimeout,
    UpstreamUnavailable,
)


async def make_client(settings) -> UpstreamClient:
    return UpstreamClient(settings)


async def test_handshake_sent_once(fake_foremka: FakeForemka, settings) -> None:
    client = await make_client(settings)
    try:
        await client.list_tools()
        await client.list_tools()
        await client.call_tool("status", {})
    finally:
        await client.aclose()

    assert len(fake_foremka.requests_for("initialize")) == 1
    assert len(fake_foremka.requests_for("notifications/initialized")) == 1
    assert client.server_info == {
        "name": "foremka",
        "title": "Foremka CAD",
        "version": "1.0.0",
    }
    assert client.instructions == "Fake Foremka instructions."
    assert client.protocol_version == "2025-06-18"


async def test_initialize_is_cached(fake_foremka: FakeForemka, settings) -> None:
    client = UpstreamClient(settings)
    try:
        first = await client.initialize()
        second = await client.initialize()
    finally:
        await client.aclose()
    assert first is second
    assert first["serverInfo"]["name"] == "foremka"


async def test_json_response_parsed(fake_foremka: FakeForemka, settings) -> None:
    client = UpstreamClient(settings)
    try:
        tools = await client.list_tools()
    finally:
        await client.aclose()
    assert len(tools) == 24
    names = {tool["name"] for tool in tools}
    assert {"status", "run_script", "save_project", "ui"} <= names


async def call(fake: FakeForemka, settings, name: str, arguments: dict, **kwargs):
    client = UpstreamClient(settings)
    try:
        return await client.call_tool(name, arguments, **kwargs)
    finally:
        await client.aclose()


async def test_sse_keepalive_and_progress(fake_foremka: FakeForemka, settings) -> None:
    fake_foremka.set_json("status", {"connected": True, "project": "p"})
    progress: list[dict] = []

    async def on_progress(params: dict) -> None:
        progress.append(params)

    result = await call(fake_foremka, settings, "status", {}, progress_token=7, on_progress=on_progress)

    assert json.loads(result["content"][0]["text"])["project"] == "p"
    assert progress == [{"progressToken": 7, "progress": 1, "total": 2, "message": "still computing…"}]
    call_request = fake_foremka.requests_for("tools/call")[0]
    assert call_request["body"]["params"]["_meta"] == {"progressToken": 7}
    assert "text/event-stream" in call_request["headers"]["Accept"]


async def test_sse_without_progress_token(fake_foremka: FakeForemka, settings) -> None:
    fake_foremka.set_json("status", {"connected": True})
    result = await call(fake_foremka, settings, "status", {})
    assert json.loads(result["content"][0]["text"]) == {"connected": True}


async def test_rpc_error(fake_foremka: FakeForemka, settings) -> None:
    fake_foremka.set_response("status", {"__error__": {"code": -32602, "message": "nie ma bryły"}})
    client = UpstreamClient(settings)
    try:
        with pytest.raises(UpstreamRPCError) as excinfo:
            await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert excinfo.value.rpc_code == -32602
    assert "nie ma bryły" in excinfo.value.message


async def test_401_retried_after_token_rotation(fake_foremka: FakeForemka, settings) -> None:
    fake_foremka.set_json("status", {"connected": True})
    client = UpstreamClient(settings)
    try:
        await client.list_tools()  # handshake first
        fake_foremka.rotate_token()
        fake_foremka.fail_next(401)
        result = await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert json.loads(result["content"][0]["text"])["connected"] is True
    # The 401 attempt and the retry both reached the fake; only the retry succeeded.
    assert len(fake_foremka.requests_for("tools/call")) == 2


async def test_401_twice_raises_auth_error(fake_foremka: FakeForemka, settings) -> None:
    client = UpstreamClient(settings)
    try:
        await client.list_tools()
        fake_foremka.fail_next(401, times=2)
        with pytest.raises(UpstreamAuthError) as excinfo:
            await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert "mcp-local.json" in excinfo.value.message


async def test_closed_port_is_unavailable(tmp_path: Path) -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    settings = make_settings(
        tmp_path,
        mcp_url=f"http://127.0.0.1:{port}/api/mcp",
        mcp_token="fml_" + "a" * 43,
    )
    client = UpstreamClient(settings)
    try:
        with pytest.raises(UpstreamUnavailable):
            await client.call_tool("status", {})
    finally:
        await client.aclose()


async def test_missing_endpoint_is_unavailable(tmp_path: Path) -> None:
    client = UpstreamClient(make_settings(tmp_path))
    try:
        with pytest.raises(UpstreamUnavailable):
            await client.call_tool("status", {})
    finally:
        await client.aclose()


async def test_no_origin_header(fake_foremka: FakeForemka, settings) -> None:
    client = UpstreamClient(settings)
    try:
        await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert fake_foremka.requests
    for request in fake_foremka.requests:
        header_names = {name.lower() for name in request["headers"]}
        assert "origin" not in header_names
        assert "authorization" not in header_names


async def test_http_error_message_is_redacted(fake_foremka: FakeForemka, settings) -> None:
    client = UpstreamClient(settings)
    try:
        await client.list_tools()
        fake_foremka.fail_next(500)
        with pytest.raises(UpstreamHTTPError) as excinfo:
            await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert excinfo.value.status == 500
    assert "fml_***" in excinfo.value.message
    assert fake_foremka.token not in excinfo.value.message


async def test_call_timeout(fake_foremka: FakeForemka, settings) -> None:
    # Make the upstream answer slower than the configured timeout instead of racing
    # a real request against a 1 ms budget (which is timing-flaky).
    fake_foremka.delay_s = 0.3
    slow = make_settings(fake_foremka.user_data_dir, call_timeout_s=0.05)
    client = UpstreamClient(slow)
    try:
        with pytest.raises(UpstreamTimeout):
            await client.call_tool("status", {})
    finally:
        await client.aclose()


async def test_rpc_error_message_redacted(fake_foremka: FakeForemka, settings) -> None:
    fake_foremka.set_response(
        "status", {"__error__": {"code": -32603, "message": f"bad token {fake_foremka.token}"}}
    )
    client = UpstreamClient(settings)
    try:
        with pytest.raises(UpstreamRPCError) as excinfo:
            await client.call_tool("status", {})
    finally:
        await client.aclose()
    assert fake_foremka.token not in excinfo.value.message
