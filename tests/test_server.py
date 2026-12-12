from __future__ import annotations

import json
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from mcp import types
from mcp.client.session import ClientSession
from mcp.server.lowlevel import NotificationOptions
from mcp.shared.memory import create_connected_server_and_client_session

from conftest import make_settings
from fake_foremka import FakeForemka
from foremka_cad_mcp.catalog import Catalog
from foremka_cad_mcp.redact import TOKEN_RE
from foremka_cad_mcp.server import RedactingFormatter, build_server
from foremka_cad_mcp.upstream import UpstreamUnavailable

LOCAL_NAMES = {
    "foremka_connection",
    "foremka_launch",
    "foremka_shutdown",
    "foremka_camera",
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
}


class StubProcess:
    def __init__(self) -> None:
        self.ensure_calls = 0
        self.listening = False

    def backend_listening(self) -> bool:
        return self.listening

    async def ensure_running(self, upstream, timeout_s: float) -> float:
        self.ensure_calls += 1
        self.listening = True
        return 0.1


class StubUpstream:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail_times = 0
        self.server_info = {"name": "foremka", "version": "1.0.0"}
        self.instructions = "stub instructions"
        self.protocol_version = "2025-06-18"
        self.live_tools: list[dict] = []

    async def call_tool(self, name, arguments, *, progress_token=None, on_progress=None):
        self.calls.append(name)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise UpstreamUnavailable("down")
        return {"content": [{"type": "text", "text": json.dumps({"ok": True, "tool": name})}]}

    async def list_tools(self) -> list[dict]:
        return self.live_tools

    async def aclose(self) -> None:
        pass


@asynccontextmanager
async def session(settings, *, server=None, **kwargs):
    server = server or build_server(settings)
    async with create_connected_server_and_client_session(server, **kwargs) as client:
        yield client


def snapshot_tools() -> list[dict]:
    path = Path(__file__).parent / "fixtures" / "upstream_tools_synthetic.json"
    return json.loads(path.read_text(encoding="utf-8"))["tools"]


def _capture_notifications(monkeypatch) -> list:
    """Record every server notification the in-memory client receives."""
    captured: list = []
    original = ClientSession._received_notification

    async def capture(self, notification):  # type: ignore[no-untyped-def]
        captured.append(notification.root)
        await original(self, notification)

    monkeypatch.setattr(ClientSession, "_received_notification", capture)
    return captured


async def test_viewport_warns_about_a_stale_frame(settings, fake_foremka: FakeForemka) -> None:
    from fake_foremka import IMAGE_PNG

    calls = {"count": 0}
    cameras = [
        {"position": [180, 180, 180], "target": [0, 0, 0]},
        {"position": [85, 85, 85], "target": [0, 0, 0]},
    ]

    def viewport(arguments: dict) -> dict:
        camera = cameras[min(calls["count"], len(cameras) - 1)]
        calls["count"] += 1
        payload = {"ok": True, "camera": camera, "workspace": "solid"}
        return {
            "content": [
                {"type": "text", "text": json.dumps(payload)},
                {"type": "image", "data": IMAGE_PNG, "mimeType": "image/png"},
            ]
        }

    fake_foremka.set_response("viewport", viewport)
    async with session(settings) as client:
        first = await client.call_tool("viewport", {})
        second = await client.call_tool("viewport", {})

    assert (first.structuredContent or {}).get("staleFrameWarning") is None
    assert second.structuredContent["staleFrame"] is True
    assert "byte-identical" in second.structuredContent["staleFrameWarning"]
    assert "staleFrameWarning" in json.loads(second.content[0].text)


async def test_simulation_mesh_failure_gets_a_hint(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json(
        "simulation",
        {"ok": False, "error": "nie udało się zbudować siatki: negative volume element"},
    )
    async with session(settings) as client:
        result = await client.call_tool("simulation", {"action": "solve"})

    assert result.isError is True
    assert result.structuredContent["upstreamIssue"] == "negative-volume-element"
    assert "meshPercent" in result.structuredContent["meshPercentHint"]
    assert "KNOWN_ISSUES" in result.structuredContent["meshPercentHint"]


async def test_other_simulation_errors_are_not_annotated(
    settings, fake_foremka: FakeForemka
) -> None:
    fake_foremka.set_json("simulation", {"ok": False, "error": "no support"})
    async with session(settings) as client:
        result = await client.call_tool("simulation", {"action": "solve"})
    assert "meshPercentHint" not in (result.structuredContent or {})


async def test_list_tools_has_38(settings) -> None:
    async with session(settings) as client:
        result = await client.list_tools()
    names = {tool.name for tool in result.tools}
    assert len(result.tools) == 38
    assert LOCAL_NAMES <= names
    assert {"status", "run_script", "save_project", "ui"} <= names


async def test_instructions_mention_local_tools(settings) -> None:
    server = build_server(settings)
    instructions = server.instructions or ""
    assert "foremka_launch" in instructions
    assert "foremka_checkpoint" in instructions
    assert "Foremka's own guidance" in instructions
    options = server.create_initialization_options(NotificationOptions(tools_changed=True))
    assert options.capabilities.tools is not None
    assert options.capabilities.tools.listChanged is True


async def test_local_tool_result_is_pure_json(settings, fake_foremka: FakeForemka) -> None:
    server = build_server(settings)
    ctx = server.app_context  # type: ignore[attr-defined]
    ctx.process.listening = True
    async with session(settings, server=server) as client:
        result = await client.call_tool("foremka_connection", {})
    assert result.isError is False
    payload = json.loads(result.content[0].text)
    assert payload["ok"] is True
    assert payload["backend_listening"] is True
    assert fake_foremka.token not in result.content[0].text


async def test_proxied_measure(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json("measure", {"bodies": [{"name": "Bryła1", "size": [60, 8, 40]}]})
    async with session(settings) as client:
        result = await client.call_tool("measure", {})
    assert result.isError is False
    payload = json.loads(result.content[0].text)
    assert payload["bodies"][0]["size"] == [60, 8, 40]


async def test_image_content_preserved(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        result = await client.call_tool("views", {})
    assert result.isError is False
    images = [item for item in result.content if isinstance(item, types.ImageContent)]
    assert len(images) == 1
    assert images[0].mimeType == "image/png"
    assert images[0].data


async def test_upstream_is_error_preserved(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_response(
        "run_script",
        {
            "isError": True,
            "content": [{"type": "text", "text": json.dumps({"ok": False, "error": "syntax error"})}],
        },
    )
    async with session(settings) as client:
        result = await client.call_tool("run_script", {"source": "nope"})
    assert result.isError is True
    assert json.loads(result.content[0].text)["error"] == "syntax error"


async def test_progress_notifications_reach_client(settings, fake_foremka: FakeForemka) -> None:
    observed: list[tuple[float, float | None, str | None]] = []

    async def progress(amount: float, total: float | None, message: str | None) -> None:
        observed.append((amount, total, message))

    async with session(settings) as client:
        await client.call_tool("status", {}, progress_callback=progress)

    assert observed == [(1, 2, "still computing…")]


async def test_unknown_tool_is_invalid_arguments(settings) -> None:
    async with session(settings) as client:
        result = await client.call_tool("foremka_nope", {})
    assert result.isError is True
    payload = json.loads(result.content[0].text)
    assert payload["error"] == "invalid_arguments"


async def test_autostart_retries_once(settings) -> None:
    upstream = StubUpstream()
    upstream.fail_times = 1
    process = StubProcess()
    settings = make_settings(
        settings.user_data_dir, autostart=True, launcher=Path("/opt/Foremka/foremka-desktop")
    )
    server = build_server(settings, upstream=upstream, process=process, catalog=Catalog.placeholder())

    async with session(settings, server=server) as client:
        result = await client.call_tool("status", {})

    assert result.isError is False
    assert upstream.calls == ["status", "status"]
    assert process.ensure_calls == 1


async def test_no_autostart_returns_not_running(settings) -> None:
    upstream = StubUpstream()
    upstream.fail_times = 1
    process = StubProcess()
    server = build_server(settings, upstream=upstream, process=process, catalog=Catalog.placeholder())

    async with session(settings, server=server) as client:
        result = await client.call_tool("status", {})

    assert result.isError is True
    payload = json.loads(result.content[0].text)
    assert payload["error"] == "foremka_not_running"
    assert "foremka_launch" in payload["message"]
    assert process.ensure_calls == 0


async def test_tools_list_changed_when_live_differs(settings, fake_foremka: FakeForemka, monkeypatch) -> None:
    live = snapshot_tools()
    live[0] = dict(live[0], name="status_v2")
    fake_foremka.extra_tools = live
    notifications = _capture_notifications(monkeypatch)

    async with session(settings) as client:
        await client.call_tool("measure", {})
        with anyio.fail_after(2):
            while not any(isinstance(item, types.ToolListChangedNotification) for item in notifications):
                await anyio.sleep(0.05)

    assert any(isinstance(item, types.ToolListChangedNotification) for item in notifications)


async def test_no_tools_list_changed_when_live_matches(
    settings, fake_foremka: FakeForemka, monkeypatch
) -> None:
    notifications = _capture_notifications(monkeypatch)
    catalog = Catalog.placeholder()
    catalog.update_from_live(snapshot_tools(), "synthetic")
    settings = make_settings(settings.user_data_dir)
    server = build_server(settings, catalog=catalog)

    async with session(settings, server=server) as client:
        await client.call_tool("measure", {})
        await anyio.sleep(0.2)

    assert not any(isinstance(item, types.ToolListChangedNotification) for item in notifications)


async def test_live_catalogue_is_used_after_first_call(settings, fake_foremka: FakeForemka) -> None:
    live = snapshot_tools()
    live[0] = dict(live[0], description="changed description")
    fake_foremka.extra_tools = live
    server = build_server(settings)

    async with session(settings, server=server) as client:
        await client.call_tool("measure", {})
        listed = await client.list_tools()

    catalog = server.app_context.catalog  # type: ignore[attr-defined]
    assert catalog.source == "live"
    status = next(tool for tool in listed.tools if tool.name == live[0]["name"])
    assert status.description == "changed description"
    cache_files = list(settings.cache_dir.glob("catalog-*.json"))
    assert len(cache_files) == 1
    if sys.platform != "win32":
        assert (cache_files[0].stat().st_mode & 0o777) == 0o600
    assert cache_files[0].read_text(encoding="utf-8")


async def test_invalid_argument_errors_are_results(settings, fake_foremka: FakeForemka) -> None:
    async with session(settings) as client:
        result = await client.call_tool("foremka_shutdown", {"force": "nope"})
    assert result.isError is True
    assert json.loads(result.content[0].text)["error"] == "invalid_arguments"


def test_delivered_result_redacts_and_normalizes_is_error() -> None:
    from foremka_cad_mcp.late import LateEntry
    from foremka_cad_mcp.server import _delivered_result

    token = "fml_" + "a" * 43
    entry = LateEntry(
        call="c1",
        tool="run_script",
        seconds=1.5,
        result={
            "content": [
                {"type": "text", "text": json.dumps({"ok": False, "error": f"bad {token}"})}
            ]
        },
        is_error=False,
        lost=False,
        stored_at=0.0,
    )
    delivered = _delivered_result(entry)
    text = delivered.content[0].text
    assert token not in text
    assert "fml_***" in text
    assert delivered.isError is True
    assert delivered.structuredContent == json.loads(text)
    assert delivered.structuredContent["deliveredLate"] is True


def test_with_waited_redacts_text_and_structured_content() -> None:
    from foremka_cad_mcp.server import _with_waited

    token = "fml_" + "a" * 43
    original = types.CallToolResult(
        content=[
            types.TextContent(
                type="text", text=json.dumps({"ok": False, "stillRunning": True, "t": token})
            )
        ],
        structuredContent={"ok": False, "stillRunning": True, "t": token},
    )
    waited = _with_waited(original, 12.5)
    text = waited.content[0].text
    assert token not in text
    assert "fml_***" in text
    assert waited.structuredContent == json.loads(text)
    assert waited.structuredContent["proxyWaitedS"] == 12.5


async def test_check_design_output_is_redacted(settings, fake_foremka: FakeForemka) -> None:
    token = fake_foremka.token

    def measure(arguments: dict) -> dict:
        if arguments.get("interference"):
            return {
                "interference": [
                    {"a": token, "b": "Bryła2", "volume": 0.0, "clearance": 2.0}
                ]
            }
        return {
            "bodies": [
                {"name": token, "size": [10, 2, 10], "volume": 200.0},
                {"name": "Bryła2", "size": [5, 2, 5], "volume": 50.0},
            ]
        }

    fake_foremka.set_json_callable("measure", measure)
    async with session(settings) as client:
        result = await client.call_tool(
            "foremka_check_design", {"rules": {"no_interference": True}}
        )

    text = result.content[0].text
    assert token not in text
    assert "fml_***" in text
    assert result.structuredContent is not None
    assert token not in json.dumps(result.structuredContent)


async def test_empty_live_tool_list_keeps_the_bundled_tools(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.extra_tools = []
    server = build_server(settings)

    async with session(settings, server=server) as client:
        first = await client.call_tool("measure", {})
        assert first.isError is False
        catalog = server.app_context.catalog  # type: ignore[attr-defined]
        assert catalog.source == "placeholder"
        assert len(catalog.tools) == 24
        listed = await client.list_tools()
        assert len(listed.tools) == 38

        # A later non-empty answer is accepted; the empty one did not disable refreshes.
        fake_foremka.extra_tools = snapshot_tools()
        await client.call_tool("measure", {})
        assert catalog.source == "live"
        assert len(catalog.tools) == 24


async def test_upstream_text_content_is_redacted(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_response(
        "status",
        {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"ok": True, "token": fake_foremka.token}),
                }
            ]
        },
    )

    async with session(settings) as client:
        result = await client.call_tool("status", {})

    text = result.content[0].text
    assert TOKEN_RE.search(text) is None
    assert "fml_***" in text


def test_redacting_formatter_scrubs_messages_and_tracebacks() -> None:
    token = "fml_" + "a" * 43
    formatter = RedactingFormatter("%(message)s")

    record = logging.LogRecord("test", logging.ERROR, __file__, 1, "bad %s", (token,), None)
    formatted = formatter.format(record)
    assert TOKEN_RE.search(formatted) is None
    assert "fml_***" in formatted

    try:
        raise ValueError(f"boom {token}")
    except ValueError:
        error_record = logging.LogRecord("test", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    formatted = formatter.format(error_record)
    assert TOKEN_RE.search(formatted) is None
    assert "fml_***" in formatted


async def test_launch_refreshes_the_catalogue_and_notifies(
    settings, fake_foremka: FakeForemka, monkeypatch
) -> None:
    notifications = _capture_notifications(monkeypatch)
    server = build_server(settings)

    async with session(settings, server=server) as client:
        result = await client.call_tool("foremka_launch", {})
        assert result.isError is False
        with anyio.fail_after(2):
            while not any(
                isinstance(item, types.ToolListChangedNotification) for item in notifications
            ):
                await anyio.sleep(0.05)

    catalog = server.app_context.catalog  # type: ignore[attr-defined]
    assert catalog.source == "live"
    assert len(catalog.tools) == 24
    assert any(isinstance(item, types.ToolListChangedNotification) for item in notifications)
