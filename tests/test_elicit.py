from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from helpers_v2 import StubProcess, install_status
from mcp import types
from mcp.shared.memory import create_connected_server_and_client_session

from fake_foremka import FakeForemka, write_synthetic_fmk
from foremka_cad_mcp.checkpoints import CheckpointStore
from foremka_cad_mcp.server import build_server


@asynccontextmanager
async def session(settings, process: StubProcess, callback=None):
    server = build_server(settings, process=process)
    async with create_connected_server_and_client_session(
        server, elicitation_callback=callback
    ) as client:
        yield client


async def accept(context, params: types.ElicitRequestParams):
    return types.ElicitResult(action="accept", content={"potwierdz": True})


async def decline(context, params: types.ElicitRequestParams):
    return types.ElicitResult(action="decline")


def payload(result: types.CallToolResult) -> dict:
    return json.loads(result.content[0].text)


async def test_open_file_accepts_via_elicitation(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = write_synthetic_fmk(tmp_path / "widget.fmk")
    install_status(fake_foremka, project="old", unsaved=True)
    process = StubProcess()

    def on_forward(path: Path) -> None:
        install_status(fake_foremka, project=path.stem, unsaved=False)

    process.on_forward = on_forward

    async with session(settings, process, accept) as client:
        result = await client.call_tool("foremka_open_file", {"path": str(project)})

    data = payload(result)
    assert result.isError is False, data
    assert data["kind"] == "project"
    assert data["project"] == "widget"
    assert process.forwarded == [project]


async def test_open_file_declined_via_elicitation(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = write_synthetic_fmk(tmp_path / "widget.fmk")
    install_status(fake_foremka, project="old", unsaved=True)
    process = StubProcess()

    async with session(settings, process, decline) as client:
        result = await client.call_tool("foremka_open_file", {"path": str(project)})

    data = payload(result)
    assert result.isError is True
    assert data["error"] == "declined_by_user"
    assert process.forwarded == []


async def test_open_file_without_elicitation_falls_back_to_unsaved_changes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = write_synthetic_fmk(tmp_path / "widget.fmk")
    install_status(fake_foremka, project="old", unsaved=True)
    process = StubProcess()

    async with session(settings, process, None) as client:
        result = await client.call_tool("foremka_open_file", {"path": str(project)})

    data = payload(result)
    assert result.isError is True
    assert data["error"] == "unsaved_changes"
    assert process.forwarded == []


async def test_shutdown_accepts_via_elicitation(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, unsaved=True)
    process = StubProcess()
    process.started_pid = 4321

    async with session(settings, process, accept) as client:
        result = await client.call_tool("foremka_shutdown", {})

    data = payload(result)
    assert result.isError is False, data
    assert data["stopped"] is True
    assert process.shutdown_calls == 1


async def test_shutdown_declined_via_elicitation(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, unsaved=True)
    process = StubProcess()
    process.started_pid = 4321

    async with session(settings, process, decline) as client:
        result = await client.call_tool("foremka_shutdown", {})

    data = payload(result)
    assert result.isError is True
    assert data["error"] == "declined_by_user"
    assert process.shutdown_calls == 0


async def test_restore_declined_via_elicitation(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    store = CheckpointStore(settings.checkpoint_dir, settings.checkpoint_keep)
    checkpoint = write_synthetic_fmk(store.path_for("punkt"))
    install_status(fake_foremka, project="old", unsaved=True)
    process = StubProcess()

    async with session(settings, process, decline) as client:
        result = await client.call_tool("foremka_restore", {"checkpoint": checkpoint.stem})

    data = payload(result)
    assert result.isError is True
    assert data["error"] == "declined_by_user"
    assert process.forwarded == []


async def test_release_pack_declines_non_empty_dir(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    install_status(fake_foremka)
    process = StubProcess()
    out_dir = tmp_path / "pack"
    out_dir.mkdir()
    (out_dir / "old.txt").write_text("x")

    async with session(settings, process, decline) as client:
        result = await client.call_tool(
            "foremka_release_pack", {"out_dir": str(out_dir), "name": "x"}
        )

    data = payload(result)
    assert result.isError is True
    assert data["error"] == "declined_by_user"
