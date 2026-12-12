from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from helpers_v2 import body, install_status
from mcp.shared.memory import create_connected_server_and_client_session

from conftest import make_settings
from fake_foremka import FakeForemka
from foremka_cad_mcp.catalog import Catalog
from foremka_cad_mcp.server import build_server


@asynccontextmanager
async def session(settings, catalog=None):
    server = build_server(settings, catalog=catalog)
    async with create_connected_server_and_client_session(server) as client:
        yield client, server


def checkpoints(settings) -> list[Path]:
    if not settings.checkpoint_dir.exists():
        return []
    return sorted(settings.checkpoint_dir.glob("*.fmk"))


async def test_destructive_call_creates_one_checkpoint(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("run_script", {"ok": True, "bodies": [body("Bryła1", [10, 2, 10])]})

    async with session(settings) as (client, _server):
        first = await client.call_tool("run_script", {"source": "x"})
        second = await client.call_tool("run_script", {"source": "x"})

    assert first.isError is False and second.isError is False
    created = checkpoints(settings)
    assert len(created) == 1
    assert created[0].name.endswith("-auto.fmk")


async def test_empty_project_is_not_checkpointed(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[], unsaved=False)
    fake_foremka.set_json("run_script", {"ok": True})

    async with session(settings) as (client, _server):
        await client.call_tool("run_script", {"source": "x"})

    assert checkpoints(settings) == []


async def test_checkpoint_failure_does_not_fail_the_call(
    settings, fake_foremka: FakeForemka
) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("save_project", {"ok": False, "error": "disk full"})
    fake_foremka.set_json("run_script", {"ok": True, "bodies": [body("Bryła1", [10, 2, 10])]})

    async with session(settings) as (client, _server):
        result = await client.call_tool("run_script", {"source": "x"})

    assert result.isError is False
    assert checkpoints(settings) == []


async def test_auto_checkpoint_can_be_disabled(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("run_script", {"ok": True})
    settings = make_settings(settings.user_data_dir, auto_checkpoint=False)

    async with session(settings) as (client, _server):
        await client.call_tool("run_script", {"source": "x"})

    assert checkpoints(settings) == []


async def test_replaces_counts_as_destructive_even_without_annotations(
    settings, fake_foremka: FakeForemka
) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("run_script", {"ok": True})
    # A placeholder catalogue has no annotations; run_script{replaces:true} still triggers.
    catalog = Catalog.placeholder()
    async with session(settings, catalog=catalog) as (client, _server):
        await client.call_tool("run_script", {"source": "x", "replaces": False})
        assert checkpoints(settings) == []
        await client.call_tool("run_script", {"source": "x", "replaces": True})
    assert len(checkpoints(settings)) == 1


async def test_empty_project_does_not_burn_the_cooldown(
    settings, fake_foremka: FakeForemka
) -> None:
    calls = {"count": 0}

    def status(arguments: dict) -> dict:
        calls["count"] += 1
        bodies = [] if calls["count"] == 1 else [body("Bryła1", [10, 2, 10])]
        return {"connected": True, "bodies": bodies, "version": {"build": "0.4.35"}}

    fake_foremka.set_json_callable("status", status)
    fake_foremka.set_json("run_script", {"ok": True})

    async with session(settings) as (client, server):
        await client.call_tool("run_script", {"source": "x"})
        context = server.app_context  # type: ignore[attr-defined]
        assert context.last_auto_checkpoint is None
        assert checkpoints(settings) == []

        await client.call_tool("run_script", {"source": "x"})

    assert len(checkpoints(settings)) == 1
    assert context.last_auto_checkpoint is not None


async def test_failed_checkpoint_does_not_burn_the_cooldown(
    settings, fake_foremka: FakeForemka
) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("run_script", {"ok": True})
    fake_foremka.set_json("save_project", {"ok": False, "error": "disk full"})

    async with session(settings) as (client, server):
        await client.call_tool("run_script", {"source": "x"})
        context = server.app_context  # type: ignore[attr-defined]
        assert context.last_auto_checkpoint is None
        assert checkpoints(settings) == []

        # The next call is free to try again and succeeds once the write works.
        fake_foremka.responses.pop("save_project", None)
        await client.call_tool("run_script", {"source": "x"})

    assert len(checkpoints(settings)) == 1


async def test_auto_checkpoint_works_on_a_freshly_booted_machine(
    settings, fake_foremka: FakeForemka, monkeypatch
) -> None:
    # GitHub Actions runners can be up for less than the 60 s cooldown; time.monotonic()
    # must never be mistaken for "a checkpoint happened recently".
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    fake_foremka.set_json("run_script", {"ok": True})
    monkeypatch.setattr("foremka_cad_mcp.server.time.monotonic", lambda: 5.0)

    async with session(settings) as (client, _server):
        result = await client.call_tool("run_script", {"source": "x", "replaces": True})

    assert result.isError is False
    assert len(checkpoints(settings)) == 1
