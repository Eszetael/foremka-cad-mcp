from __future__ import annotations

import json
from contextlib import asynccontextmanager

from helpers_v2 import install_status
from mcp import types
from mcp.server.lowlevel import NotificationOptions
from mcp.shared.memory import create_connected_server_and_client_session

from fake_foremka import FakeForemka, write_synthetic_fmk
from foremka_cad_mcp.server import build_server

LOCAL_TOOLS = (
    "foremka_connection",
    "foremka_launch",
    "foremka_shutdown",
    "foremka_open_file",
    "foremka_inspect_fmk",
    "foremka_checkpoint",
    "foremka_checkpoints",
    "foremka_restore",
    "foremka_diff_fmk",
    "foremka_fmk_extract_mesh",
    "foremka_release_pack",
    "foremka_export_variants",
    "foremka_check_design",
)


@asynccontextmanager
async def session(settings, **kwargs):
    server = build_server(settings)
    async with create_connected_server_and_client_session(server, **kwargs) as client:
        yield client, server


async def test_every_local_tool_has_an_output_schema(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as (client, _server):
        listed = await client.list_tools()
    tools = {tool.name: tool for tool in listed.tools}
    for name in LOCAL_TOOLS:
        assert tools[name].outputSchema is not None, name
        assert tools[name].outputSchema["type"] == "object"


async def test_text_and_structured_content_match(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[])
    async with session(settings) as (client, _server):
        connection = await client.call_tool("foremka_connection", {})
        listing = await client.call_tool("foremka_checkpoints", {})

    for result in (connection, listing):
        assert result.isError is False
        payload = json.loads(result.content[0].text)
        assert result.structuredContent == payload
        assert result.content[0].text == json.dumps(result.structuredContent)


async def test_structured_output_is_validated_by_the_client(
    settings, fake_foremka: FakeForemka
) -> None:
    # The MCP client validates structuredContent against outputSchema; a mismatch raises.
    async with session(settings) as (client, _server):
        result = await client.call_tool("foremka_checkpoints", {})
    assert isinstance(result.structuredContent, dict)
    assert result.structuredContent["ok"] is True


async def test_capabilities_include_resources_prompts_completions_logging(settings) -> None:
    server = build_server(settings)
    options = server.create_initialization_options(
        NotificationOptions(tools_changed=True, resources_changed=True)
    )
    capabilities = options.capabilities
    assert capabilities.tools is not None and capabilities.tools.listChanged is True
    assert capabilities.resources is not None and capabilities.resources.listChanged is True
    assert capabilities.prompts is not None
    assert capabilities.completions is not None
    assert capabilities.logging is not None


async def test_checkpoint_emits_a_log_notification(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[])
    messages: list[types.LoggingMessageNotificationParams] = []

    async def logging_callback(params: types.LoggingMessageNotificationParams) -> None:
        messages.append(params)

    async with session(settings, logging_callback=logging_callback) as (client, _server):
        await client.call_tool("foremka_checkpoint", {"label": "log"})

    assert messages
    assert any("checkpoint" in str(message.data) for message in messages)


async def test_inspect_fmk_tool_schema(settings, fake_foremka: FakeForemka, tmp_path) -> None:
    path = write_synthetic_fmk(tmp_path / "p.fmk")
    async with session(settings) as (client, _server):
        result = await client.call_tool("foremka_inspect_fmk", {"path": str(path)})
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["counts"]["features"] == 0
