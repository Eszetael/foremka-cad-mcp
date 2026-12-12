"""Lifecycle of the Foremka CAD desktop process.

The MCP server may start Foremka, wait until its editor tab is connected, hand a
file path to the running single instance (``second-instance`` argv), and shut
down only a process it started itself.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .config import Settings
from .discovery import DEFAULT_PORT, DiscoveryError, read_endpoint, tcp_listening
from .redact import redact
from .upstream import UpstreamClient, UpstreamError, result_json

logger = logging.getLogger(__name__)

OPENABLE_EXTENSIONS = {".fmk", ".step", ".stp", ".iges", ".igs"}

POLL_INTERVAL_S = 0.5
FORWARD_TIMEOUT_S = 15.0
FORCE_GRACE_S = 5.0
LOG_TAIL_LINES = 20
WINDOW_STATE_FILE = "window-state.json"

# Chromium throttles WebGL rendering in unfocused or occluded windows, so the
# viewport image can lag behind the model.  These switches are the documented
# Electron/Chromium opt-out; they are merged with FOREMKA_EXTRA_ARGS.
BACKGROUND_FLAGS = (
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--disable-background-timer-throttling",
)


def _platform_popen_kwargs() -> dict[str, object]:
    """POSIX-only process-group option; Windows rejects no keyword it does not know."""
    if sys.platform == "win32":
        return {}
    return {"start_new_session": True}


def _has_debug_port(args: list[str]) -> bool:
    return any(
        argument == "--remote-debugging-port" or argument.startswith("--remote-debugging-port=")
        for argument in args
    )


class LaunchError(Exception):
    """A lifecycle failure with a machine-readable code for the tool result."""

    def __init__(self, code: str, message: str = "", **extra: object) -> None:
        text = redact(message or code)
        super().__init__(text)
        self.code = code
        self.message = text
        self.extra = extra


class ForemkaProcess:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.proc: subprocess.Popen | None = None
        self.lock = asyncio.Lock()
        # Filled by shutdown(): which signal was used and whether the window
        # geometry had to be restored after a hard kill.
        self.last_shutdown: dict[str, object] = {}

    # ---------------------------------------------------------------- queries

    @property
    def started_pid(self) -> int | None:
        if self.proc is not None and self.proc.poll() is None:
            return self.proc.pid
        return None

    def backend_listening(self) -> bool:
        try:
            endpoint = read_endpoint(self.settings)
        except DiscoveryError:
            return False
        port = endpoint.port if endpoint is not None else DEFAULT_PORT
        return tcp_listening(port)

    def argv(self, *files: str) -> list[str]:
        launcher = self.settings.launcher
        if launcher is None:
            raise LaunchError(
                "foremka_not_installed",
                "Foremka CAD was not found on this computer; set FOREMKA_LAUNCHER to its launcher.",
            )
        argv = [str(launcher)]
        if Path(launcher).name == "foremka-desktop":
            argv.append("--no-sandbox")
        argv.extend(self._launch_flags())
        argv.extend(str(path) for path in files)
        return argv

    def _launch_flags(self) -> list[str]:
        """FOREMKA_EXTRA_ARGS first, then the default Chromium switches, without duplicates."""
        flags: list[str] = list(self.settings.extra_args)
        if self.settings.background_flags:
            flags.extend(BACKGROUND_FLAGS)
        if self.settings.cdp_port is not None and not _has_debug_port(flags):
            flags.append(f"--remote-debugging-port={self.settings.cdp_port}")
        seen: set[str] = set()
        unique: list[str] = []
        for flag in flags:
            if flag not in seen:
                seen.add(flag)
                unique.append(flag)
        return unique

    # ------------------------------------------------------------ operations

    async def launch(self, *files: str) -> int:
        async with self.lock:
            return await self._launch(*files)

    async def wait_ready(self, upstream: UpstreamClient, timeout_s: float) -> float:
        async with self.lock:
            return await self._wait_ready(upstream, timeout_s)

    async def shutdown(self, *, timeout_s: float = 15.0, force: bool = False) -> str:
        async with self.lock:
            return await self._shutdown(timeout_s, force)

    async def forward_file(self, path: Path) -> None:
        async with self.lock:
            await self._forward_file(path)

    async def start(
        self,
        upstream: UpstreamClient,
        *,
        wait: bool = True,
        timeout_s: float = 60.0,
        files: list[str] | None = None,
    ) -> tuple[bool, bool, int | None, float]:
        """Launch if needed and optionally wait for the editor.

        Returns ``(launched, already_running, pid, waited_s)``.  A process this
        server already started but which is still booting is reused instead of
        spawning a second single-instance GUI (which would lose PID ownership).
        ``files`` is passed to the launcher only when a new process is started:
        Foremka 0.4.35 opens startup arguments reliably, while forwarding a file
        to an already-running instance is queued and may never be consumed.
        """
        async with self.lock:
            already_running = await asyncio.to_thread(self.backend_listening)
            launched = False
            pid: int | None = self.started_pid
            if not already_running and pid is None:
                pid = await self._launch(*(files or []))
                launched = True
            waited = await self._wait_ready(upstream, timeout_s) if wait else 0.0
            return launched, already_running, pid, waited

    async def ensure_running(
        self,
        upstream: UpstreamClient,
        timeout_s: float,
        *,
        files: list[str] | None = None,
    ) -> float:
        """Start Foremka only when its backend is not listening; return seconds waited."""
        async with self.lock:
            if await asyncio.to_thread(self.backend_listening):
                return 0.0
            if self.started_pid is None:
                await self._launch(*(files or []))
            return await self._wait_ready(upstream, timeout_s)

    # ---------------------------------------------------------------- command

    async def _launch(self, *files: str) -> int:
        argv = self.argv(*files)
        self.settings.launch_log.parent.mkdir(parents=True, exist_ok=True)
        log = await asyncio.to_thread(self.settings.launch_log.open, "ab")
        try:
            self.proc = await asyncio.to_thread(
                subprocess.Popen,
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **_platform_popen_kwargs(),
            )
        except OSError as exc:
            raise LaunchError("foremka_not_installed", f"could not start {argv[0]}: {exc}") from exc
        finally:
            log.close()
        logger.info("launched Foremka pid=%s argv=%s", self.proc.pid, argv)
        return self.proc.pid

    async def _wait_ready(self, upstream: UpstreamClient, timeout_s: float) -> float:
        started = time.monotonic()
        deadline = started + timeout_s
        while True:
            if self.proc is not None and self.proc.poll() is not None:
                raise LaunchError(
                    "foremka_exited",
                    f"Foremka exited during startup with code {self.proc.returncode}",
                    log_tail=self._log_tail(),
                )
            try:
                endpoint = read_endpoint(self.settings)
            except DiscoveryError:
                endpoint = None
            if endpoint is not None and await asyncio.to_thread(tcp_listening, endpoint.port):
                try:
                    status = result_json(await upstream.call_tool("status", {}))
                except UpstreamError:
                    status = {}
                else:
                    if status.get("connected") is True:
                        return time.monotonic() - started
            if time.monotonic() >= deadline:
                raise LaunchError(
                    "foremka_start_timeout",
                    f"Foremka did not connect its editor within {timeout_s:g} s",
                    log_tail=self._log_tail(),
                )
            await asyncio.sleep(POLL_INTERVAL_S)

    async def _forward_file(self, path: Path) -> None:
        if not await asyncio.to_thread(self.backend_listening):
            raise LaunchError(
                "foremka_not_running",
                "Foremka CAD is not running; call foremka_launch first.",
            )
        argv = self.argv(str(path))
        self.settings.launch_log.parent.mkdir(parents=True, exist_ok=True)
        log = await asyncio.to_thread(self.settings.launch_log.open, "ab")
        try:
            short = await asyncio.to_thread(
                subprocess.Popen,
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **_platform_popen_kwargs(),
            )
        except OSError as exc:
            raise LaunchError("foremka_not_installed", f"could not start {argv[0]}: {exc}") from exc
        finally:
            log.close()
        try:
            code = await asyncio.to_thread(short.wait, FORWARD_TIMEOUT_S)
        except subprocess.TimeoutExpired as exc:
            short.kill()
            raise LaunchError(
                "open_failed",
                f"Foremka did not accept {path.name} within {FORWARD_TIMEOUT_S:g} s",
            ) from exc
        if code != 0:
            raise LaunchError(
                "open_failed",
                f"the Foremka launcher exited with code {code} while opening {path.name}",
                log_tail=self._log_tail(),
            )

    async def _shutdown(self, timeout_s: float, force: bool = False) -> str:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            raise LaunchError(
                "not_started_by_this_server",
                "Foremka CAD was not started by this server, so it will not be stopped.",
            )
        pid = proc.pid
        started = time.monotonic()
        window_state = self._snapshot_window_state()
        # A confirmation dialog (unsaved changes, a still-running tool) can block SIGTERM
        # delivery indefinitely; force=True keeps the grace short before the hard stop.
        grace_s = min(timeout_s, FORCE_GRACE_S) if force else timeout_s
        if sys.platform == "win32":
            return await self._shutdown_windows(proc, grace_s, started, window_state)
        try:
            proc.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            self.proc = None
            return self._finish_shutdown("SIGTERM", window_state, False)
        while time.monotonic() - started < grace_s:
            if proc.poll() is not None:
                self.proc = None
                return self._finish_shutdown("SIGTERM", window_state, False)
            await asyncio.sleep(0.1)
        # The launcher may put the Electron main process into its own process
        # group, so killpg alone is not enough: kill the group, the main pid and
        # every process left in the session created for this launch.
        self._kill_posix_tree(pid, proc)
        for _ in range(50):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        self.proc = None
        return self._finish_shutdown("SIGKILL", window_state, True)

    async def _shutdown_windows(
        self,
        proc: subprocess.Popen,
        grace_s: float,
        started: float,
        window_state: tuple[bytes, int] | None,
    ) -> str:
        """Windows has no process groups or SIGKILL: terminate, then kill."""
        try:
            proc.terminate()
        except ProcessLookupError:
            self.proc = None
            return self._finish_shutdown("SIGTERM", window_state, False)
        while time.monotonic() - started < grace_s:
            if proc.poll() is not None:
                self.proc = None
                return self._finish_shutdown("SIGTERM", window_state, False)
            await asyncio.sleep(0.1)
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        for _ in range(50):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        self.proc = None
        return self._finish_shutdown("SIGKILL", window_state, True)

    def _kill_posix_tree(self, pid: int, proc: subprocess.Popen) -> None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        for member in self._session_members(pid):
            if member == os.getpid():
                continue
            try:
                os.kill(member, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                continue

    @staticmethod
    def _session_members(session_id: int) -> list[int]:
        """Pids in a POSIX session (Linux ``/proc``); empty elsewhere."""
        members: list[int] = []
        proc_root = Path("/proc")
        if not proc_root.is_dir():
            return members
        try:
            entries = list(proc_root.iterdir())
        except OSError:
            return members
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fields = stat.rsplit(")", 1)[-1].split()
            if len(fields) >= 4 and fields[3].isdigit() and int(fields[3]) == session_id:
                members.append(int(entry.name))
        return members

    def _finish_shutdown(
        self,
        signal_used: str,
        window_state: tuple[bytes, int] | None,
        restore: bool,
    ) -> str:
        restored = False
        if restore:
            restored = self._restore_window_state(window_state)
        self.last_shutdown = {
            "signal": signal_used,
            "window_state_restored": restored,
        }
        return signal_used

    def _window_state_path(self) -> Path:
        return self.settings.user_data_dir / WINDOW_STATE_FILE

    def _snapshot_window_state(self) -> tuple[bytes, int] | None:
        path = self._window_state_path()
        try:
            return path.read_bytes(), path.stat().st_mode
        except OSError:
            return None

    def _restore_window_state(self, snapshot: tuple[bytes, int] | None) -> bool:
        if snapshot is None:
            return False
        data, mode = snapshot
        path = self._window_state_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            os.chmod(path, mode)
        except OSError:
            logger.warning("could not restore %s after the hard shutdown", path, exc_info=True)
            return False
        return True

    # ----------------------------------------------------------------- helper

    def _log_tail(self) -> list[str]:
        try:
            lines = self.settings.launch_log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        return [redact(line) for line in lines[-LOG_TAIL_LINES:]]


def launch_log_tail(settings: Settings) -> list[str]:
    """Last redacted lines of the launch log (used by error results)."""
    try:
        lines = settings.launch_log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [redact(line) for line in lines[-LOG_TAIL_LINES:]]


__all__ = [
    "OPENABLE_EXTENSIONS",
    "ForemkaProcess",
    "LaunchError",
    "launch_log_tail",
]
