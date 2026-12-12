"""Shared helpers for the v2 tests (fake process, context, tool calls)."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from foremka_cad_mcp.catalog import Catalog
from foremka_cad_mcp.checkpoints import CheckpointStore
from foremka_cad_mcp.late import LateResultMailbox
from foremka_cad_mcp.local_tools import AppContext, dispatch_local, payload_of
from foremka_cad_mcp.upstream import UpstreamClient


class StubProcess:
    def __init__(self) -> None:
        self.listening = True
        self.started_pid: int | None = None
        self.forwarded: list[Path] = []
        self.start_result: tuple[bool, bool, int | None, float] = (False, True, None, 0.0)
        self.start_error: Exception | None = None
        self.wait_calls: list[float] = []
        self.start_files = None
        self.ensure_files = None
        self.wait_error: Exception | None = None
        self.on_forward = None
        self.on_wait = None
        self.shutdown_calls = 0

    def backend_listening(self) -> bool:
        return self.listening

    async def start(self, upstream, *, wait=True, timeout_s=60.0, files=None):
        self.start_files = files
        if self.start_error is not None:
            raise self.start_error
        _launched, _already, pid, _waited = self.start_result
        self.listening = True
        self.started_pid = pid
        return self.start_result

    async def ensure_running(self, upstream, timeout_s: float, *, files=None) -> float:
        self.ensure_files = files
        self.listening = True
        return 0.0

    async def wait_ready(self, upstream, timeout_s: float) -> float:
        self.wait_calls.append(timeout_s)
        if self.wait_error is not None:
            raise self.wait_error
        if self.on_wait is not None:
            self.on_wait()
        return 0.25

    async def shutdown(self, *, timeout_s: float = 15.0, force: bool = False) -> str:
        self.shutdown_calls += 1
        self.started_pid = None
        return "SIGTERM"

    async def forward_file(self, path: Path) -> None:
        self.forwarded.append(path)
        if self.on_forward is not None:
            self.on_forward(path)


@asynccontextmanager
async def context(settings, process: StubProcess | None = None, catalog: Catalog | None = None):
    process = process or StubProcess()
    upstream = UpstreamClient(settings)
    ctx = AppContext(
        settings=settings,
        upstream=upstream,
        process=process,
        catalog=catalog or Catalog.placeholder(),
        mailbox=LateResultMailbox(),
        checkpoints=CheckpointStore(settings.checkpoint_dir, settings.checkpoint_keep),
    )
    try:
        yield ctx
    finally:
        await upstream.aclose()


async def call(ctx: AppContext, name: str, arguments: dict | None = None):
    result = await dispatch_local(ctx, name, arguments or {})
    return result, payload_of(result)


def install_status(
    fake,
    *,
    bodies: list[dict] | None = None,
    project: str = "part",
    unsaved: bool = False,
    parameters: list[dict] | None = None,
    materials: list[str] | None = None,
) -> dict:
    payload = {
        "connected": True,
        "project": project,
        "bodies": bodies or [],
        "unsavedChanges": unsaved,
        "version": {"build": "0.4.35"},
        "materials": materials or ["PLA"],
    }
    if parameters is not None:
        payload["parameters"] = parameters
    fake.set_json("status", payload)
    return payload


def body(name: str, size: list[float], volume: float = 1000.0, mass: float | None = None) -> dict:
    payload = {"name": name, "size": size, "volume": volume, "area": 100.0}
    if mass is not None:
        payload["mass"] = mass
    return payload


def parameters(*pairs: tuple[str, str]) -> list[dict]:
    return [{"id": f"par-{name}", "name": name, "expression": value} for name, value in pairs]


def json_payload(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None
