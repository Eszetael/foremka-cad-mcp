from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from helpers_v2 import install_status
from mcp.shared.memory import create_connected_server_and_client_session

from conftest import make_settings
from fake_foremka import FakeForemka, text_result
from foremka_cad_mcp.late import LateResultMailbox
from foremka_cad_mcp.server import build_server


def still_running(call: str = "c1") -> dict:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {"ok": False, "stillRunning": True, "call": call, "seconds": 100, "tool": "run_script"}
                ),
            }
        ]
    }


def late_entry(call: str = "c1", width: float = 60) -> dict:
    return {
        "tool": "run_script",
        "call": call,
        "seconds": 112.3,
        "result": text_result({"ok": True, "bodies": [{"name": "Bryła1", "size": [width, 8, 40]}]}),
        "isError": False,
    }


@asynccontextmanager
async def session(settings, mailbox: LateResultMailbox | None = None):
    server = build_server(settings, mailbox=mailbox)
    async with create_connected_server_and_client_session(server) as client:
        yield client, server


def payload(result) -> dict:
    return json.loads(result.content[0].text)


async def test_still_running_result_is_delivered_from_the_mailbox(
    settings, fake_foremka: FakeForemka
) -> None:
    settings = make_settings(settings.user_data_dir, auto_checkpoint=False, wait_long_calls_s=5)
    install_status(fake_foremka, bodies=[{"name": "Bryła1", "size": [10, 8, 40]}])
    fake_foremka.set_response("run_script", still_running("c1"))
    state = {"status_calls": 0}

    def status(arguments: dict) -> dict:
        state["status_calls"] += 1
        if state["status_calls"] >= 2:
            return {
                "connected": True,
                "bodies": [{"name": "Bryła1", "size": [10, 8, 40]}],
                "finishedLate": [late_entry("c1")],
            }
        return {"connected": True, "bodies": [{"name": "Bryła1", "size": [10, 8, 40]}]}

    fake_foremka.set_json_callable("status", status)
    progress: list[tuple[float, float | None, str | None]] = []

    async def on_progress(amount: float, total: float | None, message: str | None) -> None:
        progress.append((amount, total, message))

    async with session(settings) as (client, _server):
        result = await client.call_tool("run_script", {"source": "x"}, progress_callback=on_progress)

    data = payload(result)
    assert result.isError is False
    assert data["deliveredLate"] is True
    assert data["seconds"] == 112.3
    assert data["bodies"][0]["size"] == [60, 8, 40]
    assert progress  # the proxy sent progress while waiting


async def test_agent_status_keeps_finished_late_and_mailbox_also_delivers(
    settings, fake_foremka: FakeForemka
) -> None:
    settings = make_settings(settings.user_data_dir, auto_checkpoint=False, wait_long_calls_s=5)
    install_status(fake_foremka, bodies=[{"name": "Bryła1", "size": [10, 8, 40]}])
    fake_foremka.set_response("run_script", still_running("c1"))
    state = {"calls": 0}

    def status(arguments: dict) -> dict:
        state["calls"] += 1
        if state["calls"] == 1:
            return {
                "connected": True,
                "bodies": [],
                "finishedLate": [late_entry("c1")],
            }
        return {"connected": True, "bodies": []}

    fake_foremka.set_json_callable("status", status)
    async with session(settings) as (client, _server):
        agent_status = await client.call_tool("status", {})
        result = await client.call_tool("run_script", {"source": "x"})

    assert "finishedLate" in agent_status.content[0].text
    data = payload(result)
    assert data["deliveredLate"] is True
    assert data["bodies"][0]["size"] == [60, 8, 40]


async def test_timeout_returns_the_original_still_running_payload(
    settings, fake_foremka: FakeForemka
) -> None:
    settings = make_settings(
        settings.user_data_dir, auto_checkpoint=False, wait_long_calls_s=0.5
    )
    install_status(fake_foremka, bodies=[])
    fake_foremka.set_response("run_script", still_running("c9"))

    async with session(settings) as (client, _server):
        result = await client.call_tool("run_script", {"source": "x"})

    data = payload(result)
    assert result.isError is False
    assert data["stillRunning"] is True
    assert data["proxyWaitedS"] >= 0


async def test_cancellation_does_not_stop_the_script(settings, fake_foremka: FakeForemka) -> None:
    settings = make_settings(
        settings.user_data_dir, auto_checkpoint=False, wait_long_calls_s=10
    )
    install_status(fake_foremka, bodies=[])
    fake_foremka.set_response("run_script", still_running("c7"))

    async with session(settings) as (client, _server):
        task = asyncio.create_task(client.call_tool("run_script", {"source": "x"}))
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert fake_foremka.requests_for("tools/call")
    calls = [request["body"]["params"]["name"] for request in fake_foremka.requests_for("tools/call")]
    assert "stop_script" not in calls


async def test_mailbox_is_bounded_and_expires() -> None:
    mailbox = LateResultMailbox(ttl_s=0.01, max_entries=2)
    mailbox.absorb({"finishedLate": [late_entry(f"c{index}") for index in range(4)]})
    assert len(mailbox) == 2
    assert mailbox.get("c0") is None
    assert mailbox.get("c3") is not None
