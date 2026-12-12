"""Runtime settings, read from the environment.

Every variable is optional; the defaults match a stock Foremka CAD desktop
installation. Platform-specific paths live in :mod:`platforms`.
"""

from __future__ import annotations

import math
import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import platforms

FALSE_VALUES = {"0", "false", "no", "off", ""}


def _parse_bool(name: str, value: str) -> bool:
    return value.strip().lower() not in FALSE_VALUES


def _parse_float(name: str, value: str, *, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        qualifier = "a non-negative finite number" if allow_zero else "a positive finite number"
        raise ValueError(f"{name} must be {qualifier}, got {value!r}")
    return number


def _parse_optional_port(name: str, value: str) -> int | None:
    text = value.strip()
    if not text:
        return None
    try:
        number = int(text)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer port, got {value!r}") from exc
    if number < 0 or number > 65535:
        raise ValueError(f"{name} must be between 0 and 65535, got {value!r}")
    return number


def _debug_port_from_args(args: tuple[str, ...]) -> int | None:
    for index, argument in enumerate(args):
        value: str | None = None
        if argument.startswith("--remote-debugging-port="):
            value = argument.split("=", 1)[1]
        elif argument == "--remote-debugging-port" and index + 1 < len(args):
            value = args[index + 1]
        if value is not None:
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _parse_int(name: str, value: str, *, minimum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer, got {value!r}") from exc
    if number < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    return number


def default_user_data_dir(env: Mapping[str, str] | None = None) -> Path:
    """Platform ``userData`` directory (Linux: ``$XDG_CONFIG_HOME/Foremka``)."""
    return platforms.detect(env=env).user_data_dir


def default_launch_log(env: Mapping[str, str] | None = None) -> Path:
    """``foremka.log`` next to the checkpoint store (``$XDG_STATE_HOME`` on Linux)."""
    return platforms.detect(env=env).checkpoint_dir.parent / "foremka.log"


def launcher_candidates() -> list[Path | None]:
    """Launcher paths to probe, in order of preference."""
    return list(platforms.detect().launcher_candidates)


def find_launcher() -> Path | None:
    """First launcher candidate that is an executable regular file."""
    return platforms.find_launcher(
        [candidate for candidate in launcher_candidates() if candidate is not None]
    )


@dataclass(frozen=True)
class Settings:
    user_data_dir: Path
    launcher: Path | None
    extra_args: tuple[str, ...]
    background_flags: bool
    cdp_port: int | None
    dismiss_welcome: bool
    mcp_url: str | None
    mcp_token: str | None
    autostart: bool
    start_timeout_s: float
    call_timeout_s: float
    launch_log: Path
    checkpoint_dir: Path
    checkpoint_keep: int
    auto_checkpoint: bool
    auto_checkpoint_min_s: float
    wait_long_calls_s: float
    cache_dir: Path
    platform_system: str
    portable: bool
    log_level: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        detected = platforms.detect(env=env)

        user_data = env.get("FOREMKA_USER_DATA", "").strip()
        launcher_override = env.get("FOREMKA_LAUNCHER", "").strip()
        extra_args = env.get("FOREMKA_EXTRA_ARGS", "").strip()
        background_flags = env.get("FOREMKA_BACKGROUND_FLAGS", "1")
        cdp_port = env.get("FOREMKA_CDP_PORT", "").strip()
        dismiss_welcome = env.get("FOREMKA_DISMISS_WELCOME", "1")
        mcp_url = env.get("FOREMKA_MCP_URL", "").strip() or None
        mcp_token = env.get("FOREMKA_MCP_TOKEN", "").strip() or None
        launch_log = env.get("FOREMKA_LAUNCH_LOG", "").strip()
        checkpoint_dir = env.get("FOREMKA_CHECKPOINT_DIR", "").strip()
        cache_dir = env.get("FOREMKA_CACHE_DIR", "").strip()
        log_level = env.get("FOREMKA_MCP_LOG_LEVEL", "").strip().upper() or "WARNING"
        start_timeout = env.get("FOREMKA_START_TIMEOUT_S", "60")
        call_timeout = env.get("FOREMKA_CALL_TIMEOUT_S", "300")
        autostart = env.get("FOREMKA_AUTOSTART", "1")
        checkpoint_keep = env.get("FOREMKA_CHECKPOINT_KEEP", "30")
        auto_checkpoint = env.get("FOREMKA_AUTO_CHECKPOINT", "1")
        auto_checkpoint_min = env.get("FOREMKA_AUTO_CHECKPOINT_MIN_S", "60")
        wait_long_calls = env.get("FOREMKA_WAIT_LONG_CALLS_S", "600")

        parsed_extra = tuple(shlex.split(extra_args))
        debug_port = _parse_optional_port("FOREMKA_CDP_PORT", cdp_port)
        if debug_port is None:
            debug_port = _debug_port_from_args(parsed_extra)

        return cls(
            user_data_dir=(Path(user_data).expanduser() if user_data else detected.user_data_dir),
            launcher=(
                Path(launcher_override).expanduser()
                if launcher_override
                else find_launcher()
            ),
            extra_args=parsed_extra,
            background_flags=_parse_bool("FOREMKA_BACKGROUND_FLAGS", background_flags),
            cdp_port=debug_port,
            dismiss_welcome=_parse_bool("FOREMKA_DISMISS_WELCOME", dismiss_welcome),
            mcp_url=mcp_url,
            mcp_token=mcp_token,
            autostart=_parse_bool("FOREMKA_AUTOSTART", autostart),
            start_timeout_s=_parse_float("FOREMKA_START_TIMEOUT_S", start_timeout),
            call_timeout_s=_parse_float("FOREMKA_CALL_TIMEOUT_S", call_timeout),
            launch_log=(
                Path(launch_log).expanduser()
                if launch_log
                else detected.checkpoint_dir.parent / "foremka.log"
            ),
            checkpoint_dir=(
                Path(checkpoint_dir).expanduser() if checkpoint_dir else detected.checkpoint_dir
            ),
            checkpoint_keep=_parse_int("FOREMKA_CHECKPOINT_KEEP", checkpoint_keep, minimum=1),
            auto_checkpoint=_parse_bool("FOREMKA_AUTO_CHECKPOINT", auto_checkpoint),
            auto_checkpoint_min_s=_parse_float(
                "FOREMKA_AUTO_CHECKPOINT_MIN_S", auto_checkpoint_min, allow_zero=True
            ),
            wait_long_calls_s=_parse_float(
                "FOREMKA_WAIT_LONG_CALLS_S", wait_long_calls, allow_zero=True
            ),
            cache_dir=Path(cache_dir).expanduser() if cache_dir else detected.cache_dir,
            platform_system=detected.system,
            portable=detected.portable,
            log_level=log_level,
        )
