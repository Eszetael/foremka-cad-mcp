#!/usr/bin/env python3
"""Stdio JSON-RPC smoke client for foremka-cad-mcp.

Usage:
    uv run python scripts/smoke_stdio.py          # spawns the fake upstream, no GUI
    uv run python scripts/smoke_stdio.py --live   # uses the running Foremka on this machine

The client speaks newline-delimited JSON-RPC over the server's stdin/stdout and
fails on any non-JSON stdout line or any leaked ``fml_`` token.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(ROOT / "src"))

from foremka_cad_mcp.redact import TOKEN_RE

SERVER_COMMAND = ["uv", "run", "--frozen", "foremka-cad-mcp"]
STEP_TIMEOUT_S = 20.0


def log(message: str) -> None:
    print(f"smoke_stdio: {message}", file=sys.stderr)


class Supervisor:
    """Owns the server process and its stdout/stderr readers."""

    def __init__(self, env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            SERVER_COMMAND,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self.stdout_lines: list[str] = []
        self.stderr_lines: list[str] = []
        self.messages: queue.Queue[dict] = queue.Queue()
        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_reader.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.stdout_lines.append(line)
            stripped = line.strip()
            if not stripped:
                continue
            try:
                self.messages.put(json.loads(stripped))
            except ValueError:
                log(f"non-JSON stdout line: {stripped[:200]!r}")

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr_lines.append(line)

    def send(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def request(
        self, request_id: int, method: str, params: dict | None = None, *, timeout: float = STEP_TIMEOUT_S
    ) -> dict:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.send(payload)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"no answer to {method} within {timeout:g} s")
            try:
                message = self.messages.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(f"no answer to {method} within {timeout:g} s") from exc
            if message.get("id") == request_id:
                return message

    def notify(self, method: str, params: dict | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self.send(payload)

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self._reader.join(timeout=3)
        self._stderr_reader.join(timeout=3)


def call_json(supervisor: Supervisor, request_id: int, name: str, arguments: dict) -> dict:
    response = supervisor.request(request_id, "tools/call", {"name": name, "arguments": arguments})
    if "error" in response:
        raise AssertionError(f"{name} returned a JSON-RPC error: {response['error']}")
    result = response.get("result") or {}
    content = result.get("content") or []
    if not content:
        raise AssertionError(f"{name} returned no content")
    text = content[0].get("text", "")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise AssertionError(f"{name} content is not JSON: {text[:200]!r}") from exc


def run(live: bool) -> int:
    with tempfile.TemporaryDirectory(prefix="foremka-smoke-") as tmp:
        fake = None
        env = dict(os.environ)
        env["FOREMKA_AUTOSTART"] = "0"
        env["PYTHONUNBUFFERED"] = "1"
        # Never touch the user's real catalogue cache or checkpoint store from a smoke run.
        env["FOREMKA_CACHE_DIR"] = str(Path(tmp) / "cache")
        env["FOREMKA_CHECKPOINT_DIR"] = str(Path(tmp) / "checkpoints")
        if live:
            user_data = Path("~/.config/Foremka").expanduser()
            if not (user_data / "mcp-local.json").is_file():
                log("live mode: ~/.config/Foremka/mcp-local.json not found; is Foremka running?")
                return 1
            env["FOREMKA_USER_DATA"] = str(user_data)
        else:
            sys.path.insert(0, str(TESTS))
            from fake_foremka import FakeForemka

            fake = FakeForemka(Path(tmp) / "Foremka")
            fake.__enter__()
            env["FOREMKA_USER_DATA"] = str(fake.user_data_dir)

        supervisor = Supervisor(env)
        try:
            response = supervisor.request(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"},
                },
            )
            result = response.get("result") or {}
            server_info = result.get("serverInfo") or {}
            assert server_info.get("name") == "foremka-cad-mcp", server_info
            instructions = result.get("instructions") or ""
            assert "foremka_launch" in instructions, "instructions do not mention foremka_launch"

            supervisor.notify("notifications/initialized")

            response = supervisor.request(2, "tools/list")
            tools = (response.get("result") or {}).get("tools") or []
            names = {tool.get("name") for tool in tools}
            assert len(tools) >= 29, f"only {len(tools)} tools listed"
            for required in ("foremka_connection", "run_script", "save_project"):
                assert required in names, f"{required} missing from tools/list"

            connection = call_json(supervisor, 3, "foremka_connection", {})
            assert connection.get("ok") is True, connection
            assert connection.get("backend_listening") is True, connection

            response = supervisor.request(4, "tools/call", {"name": "status", "arguments": {}})
            result = response.get("result") or {}
            assert not result.get("isError"), result
            text = (result.get("content") or [{}])[0].get("text", "")
            status = json.loads(text)
            assert status.get("connected") is True, status

            if live:
                assert connection.get("token_present") is True, connection
        finally:
            supervisor.close()
            if fake is not None:
                fake.__exit__(None, None, None)

        leaked = False
        for line in supervisor.stdout_lines:
            if TOKEN_RE.search(line):
                leaked = True
                log(f"stdout leaked a token: {line[:120]!r}")
        for line in supervisor.stderr_lines:
            if TOKEN_RE.search(line):
                leaked = True
                log(f"stderr leaked a token: {line.strip()[:120]!r}")
        assert not leaked, "a token leaked into the server output"
        for line in supervisor.stdout_lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                json.loads(stripped)
            except ValueError:
                log(f"non-JSON stdout line: {stripped[:200]!r}")
                return 1

    log("OK: initialize, tools/list, foremka_connection and status all passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use the real Foremka on this machine")
    args = parser.parse_args()
    try:
        return run(args.live)
    except (AssertionError, TimeoutError, OSError) as exc:
        log(f"FAILED: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
