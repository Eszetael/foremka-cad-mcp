"""Per-platform paths, launcher discovery and portable-edition detection.

Only Linux is verified; Windows and macOS follow Electron's standard ``userData``
layout and are marked experimental in the README.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

LINUX_PORT = 47616
PORTABLE_PORT = 47626


@dataclass(frozen=True)
class PlatformPaths:
    system: str
    home: Path
    env: Mapping[str, str]
    user_data_dir: Path
    launcher_candidates: list[Path]
    checkpoint_dir: Path
    cache_dir: Path
    default_port: int
    portable: bool = False
    notes: list[str] = field(default_factory=list)


def normalise_system(system: str | None = None) -> str:
    raw = (system or os.sys.platform).lower()
    if raw.startswith("linux"):
        return "linux"
    if raw in ("win32", "windows", "cygwin", "msys"):
        return "win32"
    if raw == "darwin" or raw.startswith("mac"):
        return "darwin"
    return raw


def _xdg(env: Mapping[str, str], name: str, fallback: Path) -> Path:
    value = env.get(name, "").strip()
    return Path(value).expanduser() if value else fallback


def detect(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    system: str | None = None,
    which: object | None = None,
) -> PlatformPaths:
    env = os.environ if env is None else env
    home = Path(home).expanduser() if home is not None else Path.home()
    system = normalise_system(system)
    which_fn = which or shutil.which

    if system == "win32":
        appdata = Path(env.get("APPDATA", str(home / "AppData" / "Roaming")))
        local = Path(env.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        program_files = Path(env.get("PROGRAMFILES", "C:/Program Files"))
        launchers = [
            local / "Programs" / "Foremka" / "Foremka.exe",
            program_files / "Foremka" / "Foremka.exe",
        ]
        user_data = appdata / "Foremka"
        state = local / "foremka-cad-mcp"
        cache = local / "foremka-cad-mcp" / "cache"
        default_port = LINUX_PORT
        portable = False
        notes = ["Windows support is experimental"]
        for launcher in launchers:
            if launcher.is_file() and (launcher.parent / "portable.txt").is_file():
                user_data = launcher.parent / "data"
                default_port = PORTABLE_PORT
                portable = True
                notes.append("portable edition detected (portable.txt)")
                break
        return PlatformPaths(
            system=system,
            home=home,
            env=env,
            user_data_dir=user_data,
            launcher_candidates=launchers,
            checkpoint_dir=state / "checkpoints",
            cache_dir=cache,
            default_port=default_port,
            portable=portable,
            notes=notes,
        )

    if system == "darwin":
        launchers = [Path("/Applications/Foremka.app/Contents/MacOS/Foremka")]
        return PlatformPaths(
            system=system,
            home=home,
            env=env,
            user_data_dir=home / "Library" / "Application Support" / "Foremka",
            launcher_candidates=launchers,
            checkpoint_dir=home / "Library" / "Application Support" / "foremka-cad-mcp" / "checkpoints",
            cache_dir=home / "Library" / "Caches" / "foremka-cad-mcp",
            default_port=LINUX_PORT,
            notes=["macOS support is experimental"],
        )

    config_base = _xdg(env, "XDG_CONFIG_HOME", home / ".config")
    state_base = _xdg(env, "XDG_STATE_HOME", home / ".local" / "state")
    cache_base = _xdg(env, "XDG_CACHE_HOME", home / ".cache")
    on_path = which_fn("foremkacad") if callable(which_fn) else None
    launchers = [
        home / ".local" / "bin" / "foremkacad",
        Path(on_path) if on_path else None,
        home / ".local" / "opt" / "foremkacad" / "opt" / "Foremka" / "foremka-desktop",
        Path("/opt/Foremka/foremka-desktop"),
    ]
    for pattern_dir in (home / "Applications", home / "Downloads"):
        try:
            launchers.extend(sorted(pattern_dir.glob("Foremka*.AppImage")))
        except OSError:
            continue
    return PlatformPaths(
        system=system,
        home=home,
        env=env,
        user_data_dir=config_base / "Foremka",
        launcher_candidates=[path for path in launchers if path is not None],
        checkpoint_dir=state_base / "foremka-cad-mcp" / "checkpoints",
        cache_dir=cache_base / "foremka-cad-mcp",
        default_port=LINUX_PORT,
    )


def find_launcher(candidates: list[Path]) -> Path | None:
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None
