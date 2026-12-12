from __future__ import annotations

import base64
import json
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from helpers_v2 import body, install_status
from mcp import types
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session

from conftest import make_settings
from fake_foremka import IMAGE_PNG, FakeForemka
from foremka_cad_mcp.checkpoints import CheckpointStore
from foremka_cad_mcp.config import Settings
from foremka_cad_mcp.server import build_server


@asynccontextmanager
async def session(settings: Settings):
    server = build_server(settings)
    async with create_connected_server_and_client_session(server) as client:
        yield client, server


def closed_settings(tmp_path: Path) -> Settings:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    user_data = tmp_path / "closed"
    user_data.mkdir()
    return make_settings(
        user_data,
        mcp_url=f"http://127.0.0.1:{port}/api/mcp",
        mcp_token="fml_" + "a" * 43,
    )


async def test_list_resources_and_templates(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as (client, _server):
        resources = await client.list_resources()
        templates = await client.list_resource_templates()

    uris = {str(item.uri) for item in resources.resources}
    assert uris == {
        "foremka://project/status",
        "foremka://project/model",
        "foremka://project/history",
        "foremka://project/views.png",
        "foremka://checkpoints",
        "foremka://guide/pl",
    }
    assert [str(item.uriTemplate) for item in templates.resourceTemplates] == [
        "foremka://reference/{language}"
    ]


async def test_read_status_model_history(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [60, 8, 40])])
    fake_foremka.set_json("read_model", {"script": "result = box([60, 8, 40])"})
    fake_foremka.set_json(
        "history", {"ok": True, "operations": [{"id": "feat-1", "name": "Box1", "kind": "box"}]}
    )

    async with session(settings) as (client, _server):
        status = await client.read_resource(types.AnyUrl("foremka://project/status"))
        model = await client.read_resource(types.AnyUrl("foremka://project/model"))
        history = await client.read_resource(types.AnyUrl("foremka://project/history"))

    status_payload = json.loads(status.contents[0].text)
    assert status_payload["bodies"][0]["name"] == "Bryła1"
    assert status.contents[0].mimeType == "application/json"
    assert model.contents[0].text == "result = box([60, 8, 40])"
    assert model.contents[0].mimeType == "text/x-foremka-script"
    history_payload = json.loads(history.contents[0].text)
    assert history_payload["operations"][0]["id"] == "feat-1"


async def test_read_views_returns_a_png_blob(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as (client, _server):
        views = await client.read_resource(types.AnyUrl("foremka://project/views.png"))

    contents = views.contents[0]
    assert isinstance(contents, types.BlobResourceContents)
    assert contents.mimeType == "image/png"
    assert base64.b64decode(contents.blob) == base64.b64decode(IMAGE_PNG)


async def test_read_checkpoints_resource(settings, fake_foremka: FakeForemka) -> None:
    store = CheckpointStore(settings.checkpoint_dir, settings.checkpoint_keep)
    from fake_foremka import write_synthetic_fmk

    write_synthetic_fmk(store.path_for("test"))
    async with session(settings) as (client, _server):
        payload = await client.read_resource(types.AnyUrl("foremka://checkpoints"))

    data = json.loads(payload.contents[0].text)
    assert len(data["checkpoints"]) == 1


async def test_read_guide(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as (client, _server):
        guide = await client.read_resource(types.AnyUrl("foremka://guide/pl"))
    assert guide.contents[0].mimeType == "text/markdown"
    assert "Foremka" in guide.contents[0].text
    assert "checkpoint" in guide.contents[0].text


async def test_reference_resource_is_cached(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_response(
        "reference",
        {"content": [{"type": "text", "text": "REFERENCE cadquery body"}]},
    )
    async with session(settings) as (client, _server):
        first = await client.read_resource(types.AnyUrl("foremka://reference/cadquery"))
        second = await client.read_resource(types.AnyUrl("foremka://reference/cadquery"))

    assert first.contents[0].text == "REFERENCE cadquery body"
    assert second.contents[0].text == "REFERENCE cadquery body"
    assert len(fake_foremka.requests_for("tools/call")) == 1


async def test_reference_unknown_language(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as (client, _server):
        with pytest.raises(McpError) as excinfo:
            await client.read_resource(types.AnyUrl("foremka://reference/klingon"))
    assert "unknown reference language" in str(excinfo.value)


async def test_not_running_resource_is_an_mcp_error(tmp_path: Path) -> None:
    async with session(closed_settings(tmp_path)) as (client, _server):
        with pytest.raises(McpError) as excinfo:
            await client.read_resource(types.AnyUrl("foremka://project/status"))
    assert "not running" in str(excinfo.value).lower()
