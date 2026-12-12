from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_foremka import FakeForemka
from foremka_cad_mcp.config import Settings


@pytest.fixture
def user_data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "Foremka"
    path.mkdir()
    return path


@pytest.fixture
def fake_foremka(user_data_dir: Path):
    with FakeForemka(user_data_dir) as fake:
        yield fake


def make_settings(
    user_data_dir: Path,
    *,
    launcher: Path | None = None,
    autostart: bool = False,
    start_timeout_s: float = 10.0,
    call_timeout_s: float = 30.0,
    launch_log: Path | None = None,
    mcp_url: str | None = None,
    mcp_token: str | None = None,
    extra_args: tuple[str, ...] = (),
    background_flags: bool = True,
    cdp_port: int | None = None,
    dismiss_welcome: bool = True,
    checkpoint_dir: Path | None = None,
    checkpoint_keep: int = 30,
    auto_checkpoint: bool = True,
    auto_checkpoint_min_s: float = 60.0,
    wait_long_calls_s: float = 600.0,
    cache_dir: Path | None = None,
    platform_system: str = "linux",
    portable: bool = False,
) -> Settings:
    base = user_data_dir.parent
    return Settings(
        user_data_dir=user_data_dir,
        launcher=launcher,
        extra_args=extra_args,
        background_flags=background_flags,
        cdp_port=cdp_port,
        dismiss_welcome=dismiss_welcome,
        mcp_url=mcp_url,
        mcp_token=mcp_token,
        autostart=autostart,
        start_timeout_s=start_timeout_s,
        call_timeout_s=call_timeout_s,
        launch_log=launch_log or base / "foremka.log",
        checkpoint_dir=checkpoint_dir or base / "checkpoints",
        checkpoint_keep=checkpoint_keep,
        auto_checkpoint=auto_checkpoint,
        auto_checkpoint_min_s=auto_checkpoint_min_s,
        wait_long_calls_s=wait_long_calls_s,
        cache_dir=cache_dir or base / "cache",
        platform_system=platform_system,
        portable=portable,
        log_level="WARNING",
    )


@pytest.fixture
def settings(user_data_dir: Path, fake_foremka: FakeForemka) -> Settings:
    return make_settings(fake_foremka.user_data_dir)
