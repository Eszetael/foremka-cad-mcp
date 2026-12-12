from __future__ import annotations

import logging
from types import SimpleNamespace

from mcp.server.lowlevel.server import request_ctx

from foremka_cad_mcp import notify

TOKEN = "fml_" + "a" * 43


class FakeSession:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send_log_message(
        self, *, level: str, data: str, logger: str | None = None
    ) -> None:
        self.messages.append(str(data))


async def test_log_to_python_redacts(caplog) -> None:
    caplog.set_level(logging.INFO, logger="foremka_cad_mcp.notify")
    await notify.log(f"checkpoint failed for {TOKEN}", "info")
    assert TOKEN not in caplog.text
    assert "fml_***" in caplog.text


async def test_log_to_client_redacts() -> None:
    session = FakeSession()
    token = request_ctx.set(SimpleNamespace(session=session))  # type: ignore[arg-type]
    try:
        await notify.log(f"restore failed for {TOKEN}", "warning")
    finally:
        request_ctx.reset(token)
    assert session.messages == ["restore failed for fml_***"]
