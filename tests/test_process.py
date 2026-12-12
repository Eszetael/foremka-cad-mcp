from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import foremka_cad_mcp.process as process_module
from conftest import make_settings
from fake_foremka import FakeForemka
from foremka_cad_mcp.process import ForemkaProcess, LaunchError
from foremka_cad_mcp.upstream import UpstreamClient

PYTHON = Path(sys.executable)
SLEEP_CODE = "import time; time.sleep(60)"
WINDOWS = sys.platform == "win32"


def write_launcher(path: Path, body: str = "#!/bin/sh\nexec sleep 300\n") -> Path:
    """A POSIX launcher file for argv-only tests (never executed on Windows)."""
    path.write_text(body, encoding="utf-8")
    if not WINDOWS:
        path.chmod(0o755)
    return path


def python_settings(base: Path, code: str, **kwargs):
    """Settings whose launcher is the current interpreter running *code*."""
    return make_settings(base, launcher=PYTHON, extra_args=("-c", code), **kwargs)


def closed_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def test_argv_adds_no_sandbox_only_for_desktop_binary(tmp_path: Path) -> None:
    desktop = write_launcher(tmp_path / "foremka-desktop")
    settings = make_settings(tmp_path, launcher=desktop, background_flags=False)
    process = ForemkaProcess(settings)
    assert process.argv("a.step") == [str(desktop), "--no-sandbox", "a.step"]

    wrapper = write_launcher(tmp_path / "foremkacad")
    settings = make_settings(tmp_path, launcher=wrapper, background_flags=False)
    process = ForemkaProcess(settings)
    assert process.argv() == [str(wrapper)]


def test_argv_includes_extra_args(tmp_path: Path) -> None:
    wrapper = write_launcher(tmp_path / "foremkacad")
    settings = make_settings(
        tmp_path,
        launcher=wrapper,
        extra_args=("--flag", "two words"),
        background_flags=False,
    )
    process = ForemkaProcess(settings)
    assert process.argv("x.fmk") == [str(wrapper), "--flag", "two words", "x.fmk"]


def test_argv_adds_anti_throttling_flags_by_default(tmp_path: Path) -> None:
    wrapper = write_launcher(tmp_path / "foremkacad")
    process = ForemkaProcess(make_settings(tmp_path, launcher=wrapper))
    argv = process.argv()
    assert argv == [
        str(wrapper),
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        "--disable-background-timer-throttling",
    ]


def test_argv_merges_flags_without_duplicates_and_adds_cdp(tmp_path: Path) -> None:
    wrapper = write_launcher(tmp_path / "foremkacad")
    settings = make_settings(
        tmp_path,
        launcher=wrapper,
        extra_args=("--disable-renderer-backgrounding", "--custom"),
        cdp_port=9333,
    )
    argv = ForemkaProcess(settings).argv()
    assert argv == [
        str(wrapper),
        "--disable-renderer-backgrounding",
        "--custom",
        "--disable-backgrounding-occluded-windows",
        "--disable-background-timer-throttling",
        "--remote-debugging-port=9333",
    ]


def test_argv_can_turn_the_flags_off(tmp_path: Path) -> None:
    wrapper = write_launcher(tmp_path / "foremkacad")
    process = ForemkaProcess(
        make_settings(tmp_path, launcher=wrapper, background_flags=False)
    )
    assert process.argv() == [str(wrapper)]


def test_platform_popen_kwargs_hide_the_posix_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(process_module.sys, "platform", "win32")
    assert process_module._platform_popen_kwargs() == {}
    monkeypatch.setattr(process_module.sys, "platform", "linux")
    assert process_module._platform_popen_kwargs() == {"start_new_session": True}


async def test_argv_without_launcher_raises(tmp_path: Path) -> None:
    process = ForemkaProcess(make_settings(tmp_path))
    with pytest.raises(LaunchError) as excinfo:
        process.argv()
    assert excinfo.value.code == "foremka_not_installed"


async def test_launch_and_shutdown(tmp_path: Path) -> None:
    settings = python_settings(tmp_path, SLEEP_CODE)
    process = ForemkaProcess(settings)

    pid = await process.launch()

    assert pid > 0
    assert process.started_pid == pid
    assert process.proc is not None
    assert settings.launch_log.exists()

    signal_used = await process.shutdown()
    assert signal_used == "SIGTERM"
    assert process.started_pid is None


async def test_shutdown_refuses_foreign_process(tmp_path: Path) -> None:
    process = ForemkaProcess(make_settings(tmp_path, launcher=write_launcher(tmp_path / "x")))
    with pytest.raises(LaunchError) as excinfo:
        await process.shutdown()
    assert excinfo.value.code == "not_started_by_this_server"


async def test_wait_ready_returns_when_status_connected(
    tmp_path: Path, fake_foremka: FakeForemka
) -> None:
    settings = python_settings(fake_foremka.user_data_dir, SLEEP_CODE)
    process = ForemkaProcess(settings)
    client = UpstreamClient(settings)
    try:
        await process.launch()
        waited = await process.wait_ready(client, timeout_s=10)
    finally:
        await process.shutdown()
        await client.aclose()
    assert waited >= 0
    assert process.started_pid is None


async def test_wait_ready_keeps_polling_until_connected(
    tmp_path: Path, fake_foremka: FakeForemka
) -> None:
    settings = python_settings(fake_foremka.user_data_dir, SLEEP_CODE)
    calls = {"count": 0}

    def status(arguments: dict) -> dict:
        calls["count"] += 1
        return {"connected": calls["count"] >= 2, "project": "p"}

    fake_foremka.set_json_callable("status", status)
    process = ForemkaProcess(settings)
    client = UpstreamClient(settings)
    try:
        await process.launch()
        waited = await process.wait_ready(client, timeout_s=10)
    finally:
        await process.shutdown()
        await client.aclose()
    assert calls["count"] >= 2
    assert waited >= 0


async def test_launcher_exit_reported_with_log_tail(tmp_path: Path) -> None:
    settings = python_settings(
        tmp_path,
        "import sys; print('startup exploded', file=sys.stderr); raise SystemExit(1)",
    )
    process = ForemkaProcess(settings)
    client = UpstreamClient(settings)
    try:
        await process.launch()
        with pytest.raises(LaunchError) as excinfo:
            await process.wait_ready(client, timeout_s=5)
    finally:
        await client.aclose()
    assert excinfo.value.code == "foremka_exited"
    log_tail = excinfo.value.extra["log_tail"]
    assert any("startup exploded" in line for line in log_tail)


async def test_wait_ready_timeout(tmp_path: Path) -> None:
    settings = python_settings(tmp_path, SLEEP_CODE)
    process = ForemkaProcess(settings)
    client = UpstreamClient(settings)
    try:
        await process.launch()
        with pytest.raises(LaunchError) as excinfo:
            await process.wait_ready(client, timeout_s=0.6)
    finally:
        await process.shutdown()
        await client.aclose()
    assert excinfo.value.code == "foremka_start_timeout"


def closed_user_data(tmp_path: Path) -> Path:
    user_data = tmp_path / "udd"
    user_data.mkdir()
    (user_data / "mcp-local.json").write_text(
        json.dumps({"port": closed_port(), "token": "fml_" + "a" * 43}), encoding="utf-8"
    )
    return user_data


async def test_start_reuses_owned_booting_process(tmp_path: Path, monkeypatch) -> None:
    user_data = closed_user_data(tmp_path)
    settings = python_settings(user_data, SLEEP_CODE)
    process = ForemkaProcess(settings)
    pid = await process.launch()
    original = process.proc
    launches: list[int] = []
    original_launch = process._launch

    async def counting_launch() -> int:
        launches.append(1)
        return await original_launch()

    monkeypatch.setattr(process, "_launch", counting_launch)
    client = UpstreamClient(settings)
    try:
        launched, already_running, reused_pid, waited = await process.start(client, wait=False)
        assert launched is False
        assert already_running is False
        assert reused_pid == pid
        assert waited == 0.0
        assert process.proc is original
        assert launches == []
    finally:
        await process.shutdown(timeout_s=1, force=True)
        await client.aclose()


async def test_ensure_running_reuses_owned_booting_process(tmp_path: Path, monkeypatch) -> None:
    user_data = closed_user_data(tmp_path)
    settings = python_settings(user_data, SLEEP_CODE)
    process = ForemkaProcess(settings)
    await process.launch()
    original = process.proc
    launches: list[int] = []
    original_launch = process._launch

    async def counting_launch() -> int:
        launches.append(1)
        return await original_launch()

    monkeypatch.setattr(process, "_launch", counting_launch)
    client = UpstreamClient(settings)
    try:
        with pytest.raises(LaunchError) as excinfo:
            await process.ensure_running(client, timeout_s=0.5)
        assert excinfo.value.code == "foremka_start_timeout"
        assert launches == []
        assert process.proc is original
    finally:
        await process.shutdown(timeout_s=1, force=True)
        await client.aclose()


async def test_start_passes_files_to_a_new_launch(tmp_path: Path, monkeypatch) -> None:
    user_data = closed_user_data(tmp_path)
    settings = python_settings(user_data, SLEEP_CODE)
    process = ForemkaProcess(settings)
    calls: list[tuple[str, ...]] = []

    async def fake_launch(*files: str) -> int:
        calls.append(files)
        return 4242

    monkeypatch.setattr(process, "_launch", fake_launch)
    client = UpstreamClient(settings)
    try:
        launched, already_running, pid, _waited = await process.start(
            client, wait=False, files=["/tmp/x.fmk"]
        )
    finally:
        await client.aclose()
    assert launched is True
    assert already_running is False
    assert pid == 4242
    assert calls == [("/tmp/x.fmk",)]


async def test_start_ignores_files_when_already_running(
    tmp_path: Path, fake_foremka: FakeForemka, monkeypatch
) -> None:
    settings = python_settings(fake_foremka.user_data_dir, SLEEP_CODE)
    process = ForemkaProcess(settings)
    calls: list[tuple[str, ...]] = []

    async def fake_launch(*files: str) -> int:
        calls.append(files)
        return 1

    monkeypatch.setattr(process, "_launch", fake_launch)
    client = UpstreamClient(settings)
    try:
        launched, already_running, _pid, _waited = await process.start(
            client, wait=False, files=["/tmp/x.fmk"]
        )
    finally:
        await client.aclose()
    assert launched is False
    assert already_running is True
    assert calls == []


async def test_start_reports_already_running(tmp_path: Path, fake_foremka: FakeForemka) -> None:
    settings = python_settings(fake_foremka.user_data_dir, SLEEP_CODE)
    process = ForemkaProcess(settings)
    client = UpstreamClient(settings)
    try:
        launched, already_running, pid, waited = await process.start(
            client, wait=True, timeout_s=5
        )
    finally:
        await client.aclose()
    assert launched is False
    assert already_running is True
    assert pid is None
    assert waited >= 0


async def test_forward_file_when_not_listening(tmp_path: Path) -> None:
    user_data = tmp_path / "udd"
    user_data.mkdir()
    port = closed_port()
    (user_data / "mcp-local.json").write_text(
        json.dumps({"port": port, "token": "fml_" + "a" * 43}), encoding="utf-8"
    )
    settings = python_settings(user_data, SLEEP_CODE)
    process = ForemkaProcess(settings)
    with pytest.raises(LaunchError) as excinfo:
        await process.forward_file(tmp_path / "x.fmk")
    assert excinfo.value.code == "foremka_not_running"


async def test_forward_file_success_and_failure(
    tmp_path: Path, fake_foremka: FakeForemka
) -> None:
    process = ForemkaProcess(
        python_settings(fake_foremka.user_data_dir, "raise SystemExit(0)")
    )
    await process.forward_file(tmp_path / "x.fmk")

    process = ForemkaProcess(
        python_settings(fake_foremka.user_data_dir, "raise SystemExit(3)")
    )
    with pytest.raises(LaunchError) as excinfo:
        await process.forward_file(tmp_path / "x.fmk")
    assert excinfo.value.code == "open_failed"


async def test_shutdown_escalates_to_sigkill_when_sigterm_is_blocked(
    tmp_path: Path,
) -> None:
    if WINDOWS:  # pragma: no cover - POSIX process groups only
        pytest.skip("POSIX process groups")
    # A modal dialog (unsaved changes, a still-running tool) can delay SIGTERM; force
    # keeps the grace short and escalates to SIGKILL so no dialog is left on the desktop.
    launcher = write_launcher(
        tmp_path / "foremkacad", "#!/bin/sh\ntrap '' TERM\nwhile true; do sleep 1; done\n"
    )
    settings = make_settings(tmp_path, launcher=launcher)
    process = ForemkaProcess(settings)
    pid = await process.launch()
    await asyncio.sleep(0.5)  # let the shell install its TERM trap
    try:
        signal_used = await process.shutdown(timeout_s=0.5, force=True)
    finally:
        if process.proc is not None and process.proc.poll() is None:  # pragma: no cover
            process.proc.kill()
    assert signal_used == "SIGKILL"
    assert process.started_pid is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_shutdown_restores_window_state_after_sigkill(tmp_path: Path) -> None:
    if WINDOWS:  # pragma: no cover - POSIX process groups only
        pytest.skip("POSIX process groups")
    launcher = write_launcher(
        tmp_path / "foremkacad", "#!/bin/sh\ntrap '' TERM\nwhile true; do sleep 1; done\n"
    )
    settings = make_settings(tmp_path, launcher=launcher)
    state_file = settings.user_data_dir / "window-state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    original = b'{"width": 1440, "height": 900, "maximized": true}'
    state_file.write_bytes(original)
    process = ForemkaProcess(settings)
    await process.launch()
    await asyncio.sleep(0.5)
    try:
        signal_used = await process.shutdown(timeout_s=0.3, force=True)
    finally:
        if process.proc is not None and process.proc.poll() is None:  # pragma: no cover
            process.proc.kill()
    assert signal_used == "SIGKILL"
    assert state_file.read_bytes() == original
    assert process.last_shutdown["window_state_restored"] is True


def test_session_members_finds_a_new_session(tmp_path: Path) -> None:
    if sys.platform != "linux":  # pragma: no cover - /proc only
        pytest.skip("Linux /proc session scan")
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    try:
        assert child.pid in ForemkaProcess._session_members(child.pid)
    finally:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=5)


async def test_shutdown_escalates_after_timeout_without_force(tmp_path: Path) -> None:
    if WINDOWS:  # pragma: no cover - POSIX process groups only
        pytest.skip("POSIX process groups")
    launcher = write_launcher(
        tmp_path / "foremkacad", "#!/bin/sh\ntrap '' TERM\nwhile true; do sleep 1; done\n"
    )
    process = ForemkaProcess(make_settings(tmp_path, launcher=launcher))
    await process.launch()
    await asyncio.sleep(0.5)  # let the shell install its TERM trap
    signal_used = await process.shutdown(timeout_s=0.5)
    assert signal_used == "SIGKILL"


class _WindowsFakeProc:
    """Popen stand-in for the Windows shutdown branch."""

    def __init__(self) -> None:
        self.pid = 4242
        self._returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = 0

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9

    def send_signal(self, signum: int) -> None:  # pragma: no cover - must not be used
        raise AssertionError("send_signal must not be used on Windows")


async def test_windows_shutdown_terminates_without_killpg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module.sys, "platform", "win32")
    monkeypatch.setattr(
        process_module.os,
        "killpg",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("killpg on Windows")),
        raising=False,
    )
    process = ForemkaProcess(make_settings(tmp_path, launcher=PYTHON))
    fake = _WindowsFakeProc()
    process.proc = fake  # type: ignore[assignment]
    signal_used = await process.shutdown(timeout_s=0.2, force=True)
    assert signal_used == "SIGTERM"
    assert fake.terminated is True
    assert process.proc is None


async def test_windows_shutdown_escalates_to_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_module.sys, "platform", "win32")
    monkeypatch.setattr(
        process_module.os,
        "killpg",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("killpg on Windows")),
        raising=False,
    )
    process = ForemkaProcess(make_settings(tmp_path, launcher=PYTHON))
    fake = _WindowsFakeProc()
    fake.terminate = lambda: None  # type: ignore[method-assign]
    process.proc = fake  # type: ignore[assignment]
    signal_used = await process.shutdown(timeout_s=0.2, force=True)
    assert signal_used == "SIGKILL"
    assert fake.killed is True
    assert process.proc is None


async def test_backend_listening_uses_endpoint_port(
    tmp_path: Path, fake_foremka: FakeForemka
) -> None:
    process = ForemkaProcess(make_settings(fake_foremka.user_data_dir))
    assert process.backend_listening() is True
