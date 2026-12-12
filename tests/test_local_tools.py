from __future__ import annotations

import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from conftest import make_settings
from fake_foremka import FakeForemka
from foremka_cad_mcp import local_tools as local_tools_module
from foremka_cad_mcp.catalog import Catalog
from foremka_cad_mcp.local_tools import (
    AppContext,
    dispatch_local,
    error_result,
    payload_of,
    text_result,
)
from foremka_cad_mcp.process import LaunchError
from foremka_cad_mcp.redact import TOKEN_RE
from foremka_cad_mcp.upstream import UpstreamClient
from test_fmk import build_fmk

MINUS = "\u2212"


def _closed_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class StubProcess:
    def __init__(self) -> None:
        self.listening = False
        self.pid: int | None = None
        self.started_pid: int | None = None
        self.forwarded: list[Path] = []
        self.start_calls: list[tuple[bool, float]] = []
        self.ensure_calls = 0
        self.shutdown_calls = 0
        self.force_calls: list[bool] = []
        self.start_result: tuple[bool, bool, int | None, float] = (False, True, None, 0.0)
        self.start_error: Exception | None = None
        self.wait_calls: list[float] = []
        self.start_files = None
        self.ensure_files = None
        self.wait_error: Exception | None = None
        self.on_forward = None
        self.on_wait = None

    def backend_listening(self) -> bool:
        return self.listening

    async def start(self, upstream, *, wait=True, timeout_s=60.0, files=None):
        self.start_calls.append((wait, timeout_s))
        self.start_files = files
        if self.start_error is not None:
            raise self.start_error
        _launched, _already, pid, _waited = self.start_result
        self.listening = True
        self.started_pid = pid
        return self.start_result

    async def ensure_running(self, upstream, timeout_s: float, *, files=None) -> float:
        self.ensure_calls += 1
        self.ensure_files = files
        self.listening = True
        return 0.0

    async def wait_ready(self, upstream, timeout_s: float) -> float:
        self.wait_calls.append(timeout_s)
        if self.wait_error is not None:
            raise self.wait_error
        if self.on_wait is not None:
            self.on_wait()
        self.listening = True
        return 0.25

    async def shutdown(self, *, timeout_s: float = 15.0, force: bool = False) -> str:
        self.shutdown_calls += 1
        self.force_calls.append(force)
        self.started_pid = None
        self.listening = False
        return "SIGTERM"

    async def forward_file(self, path: Path) -> None:
        self.forwarded.append(path)
        if self.on_forward is not None:
            self.on_forward(path)


@asynccontextmanager
async def context(settings, process: StubProcess | None = None):
    process = process or StubProcess()
    upstream = UpstreamClient(settings)
    ctx = AppContext(settings=settings, upstream=upstream, process=process, catalog=Catalog.placeholder())
    try:
        yield ctx
    finally:
        await upstream.aclose()


async def call(ctx: AppContext, name: str, arguments: dict | None = None):
    result = await dispatch_local(ctx, name, arguments or {})
    payload = payload_of(result)
    return result, payload


def assert_no_token(result, token: str) -> None:
    for item in result.content:
        text = getattr(item, "text", "")
        assert token not in text
        assert TOKEN_RE.search(text) is None


# ------------------------------------------------------------------ connection


async def test_connection_while_running(settings, fake_foremka: FakeForemka) -> None:
    async with context(settings) as ctx:
        ctx.process.listening = True
        result, payload = await call(ctx, "foremka_connection")

    assert result.isError is False
    assert payload["ok"] is True
    assert payload["installed"] is False
    assert payload["launcher"] is None
    assert payload["user_data_dir"] == str(fake_foremka.user_data_dir)
    assert payload["settings_file"] == str(fake_foremka.user_data_dir / "mcp-local.json")
    assert payload["settings_file_found"] is True
    assert payload["endpoint"] == {
        "url": fake_foremka.url,
        "port": fake_foremka.port,
        "source": "file",
    }
    assert payload["token_present"] is True
    assert payload["backend_listening"] is True
    assert payload["editor_connected"] is True
    assert payload["project"] == "(project not saved yet)"
    assert payload["unsaved_changes"] is False
    assert payload["foremka_version"] == "0.4.35"
    assert payload["upstream_server"] == {
        "name": "foremka",
        "version": "1.0.0",
        "protocolVersion": "2025-06-18",
    }
    assert payload["started_by_this_server"] is False
    assert payload["pid"] is None
    assert payload["tools_source"] == "placeholder"
    assert payload["upstream_tool_count"] == 24
    assert payload["autostart"] is False
    assert "token" not in payload["endpoint"]
    assert_no_token(result, fake_foremka.token)


async def test_connection_when_down(settings, fake_foremka: FakeForemka) -> None:
    async with context(settings) as ctx:
        ctx.process.listening = False
        result, payload = await call(ctx, "foremka_connection")

    assert result.isError is False
    assert payload["backend_listening"] is False
    assert payload["editor_connected"] is None
    assert payload["project"] is None
    assert payload["unsaved_changes"] is None
    assert payload["foremka_version"] is None
    assert payload["endpoint"]["port"] == fake_foremka.port


async def test_connection_reports_unsaved_changes(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json(
        "status",
        {
            "connected": True,
            "project": "part",
            "unsavedChanges": True,
            "version": {"build": "0.4.36"},
        },
    )
    async with context(settings) as ctx:
        ctx.process.listening = True
        _, payload = await call(ctx, "foremka_connection")

    assert payload["unsaved_changes"] is True
    assert payload["foremka_version"] == "0.4.36"
    assert payload["project"] == "part"


# ---------------------------------------------------------------------- launch


async def test_launch_already_running(settings, fake_foremka: FakeForemka) -> None:
    process = StubProcess()
    process.start_result = (False, True, None, 0.0)
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_launch", {})

    assert result.isError is False
    assert payload["ok"] is True
    assert payload["launched"] is False
    assert payload["already_running"] is True
    assert payload["pid"] is None
    assert payload["ready"] is True
    assert payload["waited_s"] == 0.0
    assert payload["connection"]["editor_connected"] is True


async def test_launch_starts_process(settings) -> None:
    process = StubProcess()
    process.start_result = (True, False, 4321, 1.5)
    process.listening = False
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_launch", {"wait": True, "timeout_s": 30})

    assert payload["launched"] is True
    assert payload["already_running"] is False
    assert payload["pid"] == 4321
    assert payload["ready"] is True
    assert payload["waited_s"] == 1.5
    assert process.start_calls == [(True, 30.0)]


async def test_launch_timeout_error_carries_log_tail(settings) -> None:
    process = StubProcess()
    process.start_error = LaunchError("foremka_start_timeout", "no editor", log_tail=["line one"])
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_launch", {})

    assert result.isError is True
    assert payload["ok"] is False
    assert payload["error"] == "foremka_start_timeout"
    assert payload["log_tail"] == ["line one"]


async def test_launch_with_fmk_file(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    process = StubProcess()
    process.start_result = (True, False, 99, 0.2)
    process.listening = True
    # Launching with the file opens it at startup, so the editor already shows it.
    fake_foremka.set_json(
        "status", {"connected": True, "project": project.stem, "bodies": [{"id": "b1"}]}
    )
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_launch", {"file": str(project)})

    assert payload["ok"] is True
    assert payload["opened"]["kind"] == "project"
    assert payload["opened"]["project"] == "widget"
    assert process.start_files == [str(project)]
    # The file went into the launch argv, so it must not be forwarded again.
    assert process.forwarded == []


async def test_launch_with_fmk_file_forwards_when_already_running(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    process = StubProcess()
    process.start_result = (False, True, None, 0.0)
    process.listening = True
    fake_foremka.set_json("status", {"connected": True, "project": "old", "bodies": []})

    def on_forward(path: Path) -> None:
        fake_foremka.set_json(
            "status", {"connected": True, "project": path.stem, "bodies": [{"id": "b1"}]}
        )

    process.on_forward = on_forward
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_launch", {"file": str(project)})

    assert payload["ok"] is True
    assert process.forwarded == [project]


def test_text_result_keeps_polish_readable() -> None:
    result = text_result({"ok": True, "label": "Bryła1"})
    assert "Bryła1" in result.content[0].text
    assert "\\u0142" not in result.content[0].text


async def test_launch_rejects_bad_file_argument(settings) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_launch", {"file": "relative.fmk"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_launch_wait_false_with_file_waits_before_open(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": False, "project": "old", "unsavedChanges": False})
    process = StubProcess()
    process.start_result = (True, False, 1234, 0.0)

    def on_wait() -> None:
        fake_foremka.set_json(
            "status", {"connected": True, "project": project.stem, "bodies": [{"id": "b1"}]}
        )

    process.on_wait = on_wait

    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_launch", {"wait": False, "file": str(project)})

    assert result.isError is False, payload
    assert payload["launched"] is True
    assert payload["pid"] == 1234
    assert payload["ready"] is True
    assert payload["opened"]["kind"] == "project"
    assert payload["waited_s"] == 0.25
    assert process.wait_calls == [60.0]
    assert process.start_files == [str(project)]
    assert process.forwarded == []


async def test_launch_wait_false_with_file_keeps_metadata_on_wait_failure(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": False, "project": "old"})
    process = StubProcess()
    process.start_result = (True, False, 1234, 0.0)
    process.wait_error = LaunchError("foremka_exited", "gone", log_tail=["boom"])

    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_launch", {"wait": False, "file": str(project)})

    assert result.isError is True
    assert payload["error"] == "foremka_exited"
    assert payload["launched"] is True
    assert payload["pid"] == 1234
    assert payload["opened"] == {
        "ok": False,
        "error": "foremka_exited",
        "message": "gone",
        "log_tail": ["boom"],
    }
    assert process.forwarded == []


async def test_launch_failure_redacts_nested_error_extras(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": False, "project": "old"})
    token = fake_foremka.token
    process = StubProcess()
    process.start_result = (True, False, 1, 0.0)
    process.wait_error = LaunchError(
        "foremka_exited", "gone", ui_state={"token": token, "items": [{"deep": token}]}
    )
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_launch", {"wait": False, "file": str(project)})

    text = result.content[0].text
    assert token not in text
    assert TOKEN_RE.search(text) is None
    assert "fml_***" in text
    assert payload["opened"]["ui_state"]["items"][0]["deep"] == "fml_***"


async def test_shutdown_refuses_when_not_started(settings) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {"force": True})
    assert result.isError is True
    assert payload["error"] == "not_started_by_this_server"


async def test_shutdown_refuses_unsaved_changes(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json("status", {"connected": True, "unsavedChanges": True})
    process = StubProcess()
    process.started_pid = 4321
    process.listening = True
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {})

    assert result.isError is True
    assert payload["error"] == "unsaved_changes"
    assert payload["hint"] == "save_project first, or pass force=true after the user agreed"
    assert process.shutdown_calls == 0


async def test_shutdown_without_unsaved_changes(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json("status", {"connected": True, "unsavedChanges": False})
    process = StubProcess()
    process.started_pid = 4321
    process.listening = True
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {})

    assert result.isError is False
    assert payload["ok"] is True
    assert payload["stopped"] is True
    assert payload["pid"] == 4321
    assert payload["signal"] == "SIGTERM"
    assert isinstance(payload["waited_s"], float)
    assert process.shutdown_calls == 1
    assert process.force_calls == [False]


async def test_shutdown_force_discards_unsaved_work_first(
    settings, fake_foremka: FakeForemka
) -> None:
    state = {"unsaved": True}

    def status(arguments: dict) -> dict:
        return {"connected": True, "unsavedChanges": state["unsaved"], "bodies": []}

    def ui(arguments: dict) -> dict:
        action = arguments.get("action")
        if action == "state":
            return {"ok": True, "dialogs": []}
        if action == "run" and arguments.get("command") == "file.new":
            return {
                "ok": True,
                "dialogs": [
                    {
                        "dialog": "d1",
                        "title": "Nowy projekt",
                        "controls": [
                            {"id": "d1.1", "kind": "button", "label": "W nowym oknie"},
                            {"id": "d1.2", "kind": "button", "label": "Anuluj"},
                            {
                                "id": "d1.3",
                                "kind": "button",
                                "label": "Utwórz nowy",
                                "primary": True,
                            },
                        ],
                    }
                ],
            }
        if action == "click" and arguments.get("control") == "d1.3":
            state["unsaved"] = False
            return {"ok": True, "dialogs": []}
        return {"ok": True, "dialogs": []}

    fake_foremka.set_json_callable("status", status)
    fake_foremka.set_json_callable("ui", ui)
    process = StubProcess()
    process.started_pid = 777
    process.listening = True
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {"force": True})

    assert result.isError is False
    assert payload["discarded_unsaved_changes"] == "file.new (Utwórz nowy)"
    assert payload["shutdown_path"] == "discard_then_sigterm"
    assert payload["clean_exit"] is True
    assert process.force_calls == [True]
    calls = [
        request["body"]["params"]
        for request in fake_foremka.requests_for("tools/call")
        if request["body"]["params"]["name"] == "ui"
    ]
    arguments = [call["arguments"] for call in calls]
    assert {"action": "run", "command": "file.new"} in arguments
    assert {"action": "click", "control": "d1.3"} in arguments


async def test_shutdown_reports_window_state_restore(
    settings, fake_foremka: FakeForemka, monkeypatch
) -> None:
    process = StubProcess()
    process.started_pid = 777
    process.listening = True

    async def shutdown(*, timeout_s: float = 15.0, force: bool = False) -> str:
        process.shutdown_calls += 1
        process.started_pid = None
        process.last_shutdown = {"signal": "SIGKILL", "window_state_restored": True}
        return "SIGKILL"

    monkeypatch.setattr(process, "shutdown", shutdown)
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_shutdown", {"force": True})

    assert payload["signal"] == "SIGKILL"
    assert payload["shutdown_path"] == "window_state_restored_after_sigkill"
    assert payload["window_state_restored"] is True


async def test_shutdown_force_without_unsaved_changes(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json("status", {"connected": True, "unsavedChanges": False})
    process = StubProcess()
    process.started_pid = 777
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {"force": True})

    assert result.isError is False
    assert payload["pid"] == 777
    assert payload["discarded_unsaved_changes"] is None
    assert payload["shutdown_path"] == "sigterm"
    assert process.shutdown_calls == 1
    assert process.force_calls == [True]


async def test_shutdown_rejects_non_boolean_force(settings) -> None:
    process = StubProcess()
    process.started_pid = 1
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {"force": "yes"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_shutdown_refuses_when_status_times_out(settings) -> None:
    # The backend listens but never answers status; quitting blindly could lose work.
    port = _closed_port()
    (settings.user_data_dir / "mcp-local.json").write_text(
        f'{{"port": {port}, "token": "fml_{"a" * 43}"}}', encoding="utf-8"
    )
    process = StubProcess()
    process.started_pid = 4321
    process.listening = True
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_shutdown", {})

    assert result.isError is True
    assert payload["error"] == "foremka_timeout"
    assert "force=true" in payload["message"]
    assert payload["hint"]
    assert process.shutdown_calls == 0


async def test_launch_dismisses_the_welcome_dialog(settings, fake_foremka: FakeForemka) -> None:
    process = StubProcess()
    process.start_result = (True, False, 4321, 1.5)
    process.listening = True
    calls = {"state": 0}

    def ui(arguments: dict) -> dict:
        if arguments.get("action") == "state":
            calls["state"] += 1
            if calls["state"] == 1:
                return {
                    "ok": True,
                    "workspace": "solid",
                    "dialogs": [
                        {
                            "dialog": "d1",
                            "title": "Witaj w Foremce",
                            "controls": [
                                {"id": "d1.1", "kind": "button", "label": "Zamknij", "primary": True}
                            ],
                        }
                    ],
                }
            return {"ok": True, "workspace": "solid", "dialogs": []}
        return {"ok": True, "dialogs": []}

    fake_foremka.set_json_callable("ui", ui)
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_launch", {})

    assert payload["startup_dialogs"]["dismissed"] == ["Witaj w Foremce"]
    assert payload["startup_dialogs"]["remaining"] == []
    clicks = [
        request
        for request in fake_foremka.requests_for("tools/call")
        if request["body"]["params"]["name"] == "ui"
        and request["body"]["params"]["arguments"].get("action") == "click"
    ]
    assert clicks[-1]["body"]["params"]["arguments"]["control"] == "d1.1"


async def test_launch_can_leave_the_welcome_dialog(
    settings, fake_foremka: FakeForemka
) -> None:
    process = StubProcess()
    process.start_result = (False, True, None, 0.0)
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_launch", {"dismiss_welcome": False})
    assert "startup_dialogs" not in payload


async def test_camera_fit_uses_view_fit_and_reports_the_change(
    settings, fake_foremka: FakeForemka
) -> None:
    cameras = [
        {"lookingFrom": "iso", "position": [180, 180, 180], "target": [0, 0, 0]},
        {"lookingFrom": "iso", "position": [85, 85, 85], "target": [0, 0, 0]},
    ]
    calls = {"viewport": 0}

    def viewport(arguments: dict) -> dict:
        camera = cameras[min(calls["viewport"], len(cameras) - 1)]
        calls["viewport"] += 1
        return {"ok": True, "camera": camera, "workspace": "solid"}

    def ui(arguments: dict) -> dict:
        if arguments.get("action") == "state":
            return {"ok": True, "workspace": "solid", "dialogs": []}
        return {"ok": True, "ran": arguments.get("command")}

    fake_foremka.set_json_callable("viewport", viewport)
    fake_foremka.set_json_callable("ui", ui)
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_camera", {"action": "fit"})

    assert result.isError is False
    assert payload["command"] == "view.fit"
    assert payload["changed"] is True
    assert payload["camera_after"]["position"] == [85, 85, 85]
    assert payload["warnings"] == []
    runs = [
        request
        for request in fake_foremka.requests_for("tools/call")
        if request["body"]["params"]["name"] == "ui"
        and request["body"]["params"]["arguments"].get("action") == "run"
    ]
    assert runs[-1]["body"]["params"]["arguments"]["command"] == "view.fit"


async def test_camera_fit_warns_when_the_camera_does_not_move(
    settings, fake_foremka: FakeForemka
) -> None:
    camera = {"lookingFrom": "iso", "position": [1, 2, 3], "target": [0, 0, 0]}

    def viewport(arguments: dict) -> dict:
        return {"ok": True, "camera": camera, "workspace": "simulation"}

    def ui(arguments: dict) -> dict:
        if arguments.get("action") == "state":
            return {"ok": True, "workspace": "simulation", "dialogs": []}
        return {"ok": True}

    fake_foremka.set_json_callable("viewport", viewport)
    fake_foremka.set_json_callable("ui", ui)
    async with context(settings) as ctx:
        _, payload = await call(ctx, "foremka_camera", {"action": "face", "face": "front"})

    assert payload["changed"] is False
    assert any("camera did not change" in warning for warning in payload["warnings"])


async def test_camera_fit_margin_without_cdp_warns(settings, fake_foremka: FakeForemka) -> None:
    def ui(arguments: dict) -> dict:
        if arguments.get("action") == "state":
            return {"ok": True, "workspace": "solid", "dialogs": []}
        return {"ok": True}

    fake_foremka.set_json_callable("ui", ui)
    async with context(settings) as ctx:
        _, payload = await call(ctx, "foremka_camera", {"action": "fit", "margin": 0.1})

    assert payload["cdp_used"] is False
    assert any("margin was not applied" in warning for warning in payload["warnings"])


async def test_camera_zoom_needs_cdp(settings, fake_foremka: FakeForemka) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_camera", {"action": "zoom", "zoom": 1.5})

    assert result.isError is True
    assert payload["error"] == "cdp_not_enabled"
    assert "FOREMKA_CDP_PORT" in payload["hint"]


async def test_camera_zoom_uses_cdp_when_enabled(
    settings, fake_foremka: FakeForemka, monkeypatch
) -> None:
    monkeypatch.setattr(
        local_tools_module, "resolve_port", lambda port, user_data: 9333
    )
    calls: list[float] = []

    async def fake_zoom(port: int, factor: float) -> int:
        calls.append(factor)
        return 4

    monkeypatch.setattr(local_tools_module, "cdp_zoom", fake_zoom)
    async with context(settings) as ctx:
        ctx.settings = make_settings(
            fake_foremka.user_data_dir, cdp_port=9333
        )
        result, payload = await call(ctx, "foremka_camera", {"action": "zoom", "zoom": 1.5})

    assert result.isError is False
    assert calls == [1.5]
    assert payload["cdp_used"] is True
    assert payload["zoom_notches"] == 4


# ------------------------------------------------------------ argument strictness


@pytest.mark.parametrize(
    "tool",
    [
        "foremka_connection",
        "foremka_launch",
        "foremka_shutdown",
        "foremka_camera",
        "foremka_open_file",
        "foremka_inspect_fmk",
    ],
)
async def test_local_tools_reject_unknown_arguments(settings, tool: str) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, tool, {"bogus": 1})

    assert result.isError is True
    assert payload["error"] == "invalid_arguments"
    assert "bogus" in payload["message"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
async def test_launch_rejects_non_finite_timeout(settings, value: float) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_launch", {"timeout_s": value})

    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_error_result_redacts_nested_extras() -> None:
    token = "fml_" + "a" * 43
    result = error_result(
        "open_failed",
        "nested",
        ui_state={"token": token, "items": [token, {"deep": token}]},
    )
    text = result.content[0].text
    assert TOKEN_RE.search(text) is None
    assert "fml_***" in text


# ----------------------------------------------------------------- inspect_fmk


async def test_inspect_fmk_tool(settings, tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "part.fmk")
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_inspect_fmk", {"path": str(path)})

    assert result.isError is False
    assert payload["ok"] is True
    assert payload["counts"]["features"] == 3
    assert payload["integrity"]["ok"] is True


async def test_inspect_fmk_relative_path(settings) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_inspect_fmk", {"path": "part.fmk"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_inspect_fmk_missing_file(settings, tmp_path: Path) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_inspect_fmk", {"path": str(tmp_path / "absent.fmk")})
    assert result.isError is True
    assert payload["error"] == "file_not_found"


async def test_inspect_fmk_invalid_archive(settings, tmp_path: Path) -> None:
    bad = tmp_path / "bad.fmk"
    bad.write_text("nope", encoding="utf-8")
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_inspect_fmk", {"path": str(bad)})
    assert result.isError is True
    assert payload["error"] == "invalid_fmk"


# ------------------------------------------------------------------ open_file


def import_dialog(*, ground: bool = False, center: bool = False) -> dict:
    return {
        "ok": True,
        "workspace": "solid",
        "mode": "modeling",
        "dialogs": [
            {
                "dialog": "d1",
                "title": "Wstaw model",
                "controls": [
                    {
                        "id": "d1.1",
                        "kind": "select",
                        "label": "Góra modelu",
                        "value": "+Z (typowe dla STL, 3MF i STEP)",
                        "options": [
                            "+Z (typowe dla STL, 3MF i STEP)",
                            f"{MINUS}Z",
                            "+Y (glTF, OBJ z Blendera)",
                            f"{MINUS}Y",
                            "+X",
                            f"{MINUS}X",
                        ],
                    },
                    {"id": "d1.2", "kind": "checkbox", "label": "Postaw na podłożu", "checked": ground},
                    {
                        "id": "d1.3",
                        "kind": "checkbox",
                        "label": "Wyśrodkuj w początku układu",
                        "checked": center,
                    },
                    {"id": "d1.4", "kind": "button", "label": "Anuluj"},
                    {"id": "d1.5", "kind": "button", "label": "OK", "primary": True},
                ],
            }
        ],
    }


def install_import_fake(fake: FakeForemka, *, dialog: dict | None) -> dict[str, Any]:
    """Wire a fake import session; returns a log of ui actions."""
    state = {"ui": [], "operations": [{"id": "op-1", "kind": "box", "name": "Box1"}]}
    fake.set_json("measure", {"bodies": [{"name": "Bryła1", "size": [60, 8, 40]}]})

    def history(arguments: dict) -> dict:
        return {"ok": True, "operations": list(state["operations"]), "marker": "at the end"}

    fake.set_json_callable("history", history)

    def ui(arguments: dict) -> dict:
        state["ui"].append(arguments)
        action = arguments.get("action")
        if action == "state":
            return dialog if dialog is not None else {"ok": True, "dialogs": []}
        if action == "click" and arguments.get("control") == "d1.5":
            state["operations"].append({"id": "op-2", "kind": "import", "name": "Import part"})
        return {"ok": True}

    fake.set_json_callable("ui", ui)
    return state


async def test_open_fmk_happy_path(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": True, "project": "old", "unsavedChanges": False})
    process = StubProcess()
    process.listening = True

    def on_forward(path: Path) -> None:
        fake_foremka.set_json("status", {"connected": True, "project": path.stem, "bodies": [{"id": "b1"}]})

    process.on_forward = on_forward
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(project)})

    assert result.isError is False
    assert payload == {
        "ok": True,
        "kind": "project",
        "project": "widget",
        "bodies": [{"id": "b1"}],
    }
    assert process.forwarded == [project]


async def test_open_fmk_project_replaced_by_other_name(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": True, "project": "old"})
    process = StubProcess()
    process.listening = True

    def on_forward(path: Path) -> None:
        fake_foremka.set_json("status", {"connected": True, "project": "renamed"})

    process.on_forward = on_forward
    async with context(settings, process) as ctx:
        _, payload = await call(ctx, "foremka_open_file", {"path": str(project)})

    assert payload["ok"] is True
    assert payload["project"] == "renamed"


async def test_open_fmk_refuses_unsaved_changes(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": True, "project": "old", "unsavedChanges": True})
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(project)})

    assert result.isError is True
    assert payload["error"] == "unsaved_changes"
    assert payload["hint"]
    assert process.forwarded == []


async def test_open_fmk_discard_true_opens(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": True, "project": "old", "unsavedChanges": True})
    process = StubProcess()
    process.listening = True

    def on_forward(path: Path) -> None:
        fake_foremka.set_json("status", {"connected": True, "project": path.stem})

    process.on_forward = on_forward
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(project), "discard": True})

    assert result.isError is False
    assert payload["ok"] is True
    assert process.forwarded == [project]


async def test_open_fmk_reports_open_failure(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    project = build_fmk(tmp_path / "widget.fmk")
    fake_foremka.set_json("status", {"connected": True, "project": "old"})
    process = StubProcess()
    process.listening = True
    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(project), "timeout_s": 2})
    assert result.isError is True
    assert payload["error"] == "open_failed"


async def test_step_import_selects_axis_and_toggles_checkboxes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    state = install_import_fake(fake_foremka, dialog=import_dialog(ground=False, center=True))
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(
            ctx,
            "foremka_open_file",
            {
                "path": str(model),
                "up_axis": "-Z",
                "place_on_ground": True,
                "center": False,
                "timeout_s": 5,
            },
        )

    assert result.isError is False, payload
    assert payload["ok"] is True
    assert payload["kind"] == "import"
    assert [op["id"] for op in payload["operations"]] == ["op-2"]
    assert payload["bodies"] == [{"name": "Bryła1", "size": [60, 8, 40]}]

    actions = state["ui"]
    assert actions[0]["action"] == "state"
    set_actions = [action for action in actions if action["action"] == "set"]
    assert set_actions == [{"action": "set", "control": "d1.1", "value": f"{MINUS}Z"}]
    clicks = [action["control"] for action in actions if action["action"] == "click"]
    # checkbox 0 toggled on, checkbox 1 already checked and requested false -> toggled off, OK clicked
    assert clicks == ["d1.2", "d1.3", "d1.5"]


async def test_step_import_keeps_defaults(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    state = install_import_fake(fake_foremka, dialog=import_dialog(ground=False, center=False))
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, _payload = await call(ctx, "foremka_open_file", {"path": str(model), "timeout_s": 5})

    assert result.isError is False
    actions = state["ui"]
    assert not [action for action in actions if action["action"] == "set"]
    clicks = [action["control"] for action in actions if action["action"] == "click"]
    assert clicks == ["d1.5"]


async def test_step_import_dialog_never_appears(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    state = install_import_fake(fake_foremka, dialog=None)
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(model), "timeout_s": 2})

    assert result.isError is True
    assert payload["error"] == "import_dialog_not_found"
    assert payload["ui_state"]["dialogs"] == []
    keys = [action.get("key") for action in state["ui"] if action["action"] == "key"]
    assert keys == ["Escape"]


async def test_step_import_unmatched_axis_escapes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    dialog = import_dialog()
    dialog["dialogs"][0]["controls"][0]["options"] = ["+Z (typical)", "+Y"]
    state = install_import_fake(fake_foremka, dialog=dialog)
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(
            ctx, "foremka_open_file", {"path": str(model), "up_axis": "-X", "timeout_s": 5}
        )

    assert result.isError is True
    assert payload["error"] == "open_failed"
    keys = [action.get("key") for action in state["ui"] if action["action"] == "key"]
    assert keys == ["Escape"]


async def test_step_import_missing_select_id_escapes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    dialog = import_dialog()
    del dialog["dialogs"][0]["controls"][0]["id"]
    state = install_import_fake(fake_foremka, dialog=dialog)
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(
            ctx, "foremka_open_file", {"path": str(model), "up_axis": "-Z", "timeout_s": 5}
        )

    assert result.isError is True
    assert payload["error"] == "open_failed"
    assert "control id" in payload["message"]
    keys = [action.get("key") for action in state["ui"] if action["action"] == "key"]
    assert keys == ["Escape"]


async def test_step_import_missing_checkbox_id_escapes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    dialog = import_dialog()
    del dialog["dialogs"][0]["controls"][1]["id"]
    state = install_import_fake(fake_foremka, dialog=dialog)
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(
            ctx,
            "foremka_open_file",
            {"path": str(model), "place_on_ground": True, "timeout_s": 5},
        )

    assert result.isError is True
    assert payload["error"] == "open_failed"
    keys = [action.get("key") for action in state["ui"] if action["action"] == "key"]
    assert keys == ["Escape"]


async def test_step_import_missing_primary_id_escapes(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    dialog = import_dialog()
    del dialog["dialogs"][0]["controls"][4]["id"]
    state = install_import_fake(fake_foremka, dialog=dialog)
    process = StubProcess()
    process.listening = True

    async with context(settings, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(model), "timeout_s": 5})

    assert result.isError is True
    assert payload["error"] == "open_failed"
    keys = [action.get("key") for action in state["ui"] if action["action"] == "key"]
    assert keys == ["Escape"]


async def test_open_file_rejects_unsupported_extension(settings, tmp_path: Path) -> None:
    model = tmp_path / "notes.txt"
    model.write_text("x", encoding="utf-8")
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(model)})
    assert result.isError is True
    assert payload["error"] == "unsupported_file_type"


async def test_open_file_rejects_relative_path(settings) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": "part.step"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_open_file_rejects_missing_file(settings, tmp_path: Path) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(tmp_path / "absent.fmk")})
    assert result.isError is True
    assert payload["error"] == "file_not_found"


async def test_open_file_rejects_bad_up_axis(settings, tmp_path: Path) -> None:
    model = tmp_path / "part.step"
    model.write_text("x", encoding="utf-8")
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(model), "up_axis": "+W"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_open_file_reports_not_running(settings, tmp_path: Path) -> None:
    model = tmp_path / "part.step"
    model.write_text("x", encoding="utf-8")
    # Point the settings at a port nobody listens on; autostart stays disabled.
    port = _closed_port()
    (tmp_path / "mcp-local.json").write_text(
        f'{{"port": {port}, "token": "fml_{"a" * 43}"}}', encoding="utf-8"
    )
    down = make_settings(tmp_path, autostart=False)
    process = StubProcess()
    process.listening = False
    async with context(down, process) as ctx:
        result, payload = await call(ctx, "foremka_open_file", {"path": str(model)})
    assert result.isError is True
    assert payload["error"] == "foremka_not_running"
    assert "foremka_launch" in payload["message"]


async def test_open_file_autostarts_when_enabled(settings, tmp_path: Path) -> None:
    model = tmp_path / "part.step"
    model.write_text("x", encoding="utf-8")
    port = _closed_port()
    (tmp_path / "mcp-local.json").write_text(
        f'{{"port": {port}, "token": "fml_{"a" * 43}"}}', encoding="utf-8"
    )
    down = make_settings(tmp_path, autostart=True, launcher=tmp_path / "launcher")
    process = StubProcess()
    process.listening = False
    async with context(down, process) as ctx:
        result, _payload = await call(ctx, "foremka_open_file", {"path": str(model)})
    assert result.isError is True  # still unreachable after one autostart attempt
    assert process.ensure_calls == 1


async def test_open_file_skips_forward_when_launched_with_file(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "part.step"
    model.write_text("ISO-10303-21;", encoding="utf-8")
    install_import_fake(fake_foremka, dialog=import_dialog())
    process = StubProcess()
    process.listening = True

    async def fake_ensure(ctx, file=None):
        return {"connected": True, "unsavedChanges": False}, True

    monkeypatch.setattr(local_tools_module, "_ensure_running", fake_ensure)
    async with context(settings, process) as ctx:
        result, payload = await call(
            ctx, "foremka_open_file", {"path": str(model), "timeout_s": 5}
        )

    assert result.isError is False, payload
    assert payload["kind"] == "import"
    # The file came from the launch argv; forwarding it again would double-queue it.
    assert process.forwarded == []


@pytest.mark.parametrize(
    "value",
    [["bad", 10, 10], [10, 0, 10], [10, True, 10], [10, float("nan"), 10]],
)
async def test_check_design_rejects_invalid_size_elements(settings, value: list) -> None:
    async with context(settings) as ctx:
        result, payload = await call(
            ctx, "foremka_check_design", {"rules": {"max_size_mm": value}}
        )
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"
    assert "positive finite" in payload["message"]
