from __future__ import annotations

import sys
from pathlib import Path

from foremka_cad_mcp import platforms


def test_linux_paths(tmp_path: Path) -> None:
    env = {
        "XDG_CONFIG_HOME": str(tmp_path / "cfg"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
    }
    detected = platforms.detect(
        env=env, home=tmp_path / "home", system="linux", which=lambda name: None
    )

    assert detected.system == "linux"
    assert detected.user_data_dir == tmp_path / "cfg" / "Foremka"
    assert detected.checkpoint_dir == tmp_path / "state" / "foremka-cad-mcp" / "checkpoints"
    assert detected.cache_dir == tmp_path / "cache" / "foremka-cad-mcp"
    assert detected.default_port == 47616
    assert detected.portable is False
    assert tmp_path / "home" / ".local" / "bin" / "foremkacad" in detected.launcher_candidates
    assert Path("/opt/Foremka/foremka-desktop") in detected.launcher_candidates


def test_linux_appimage_candidates(tmp_path: Path) -> None:
    applications = tmp_path / "home" / "Applications"
    applications.mkdir(parents=True)
    appimage = applications / "Foremka-0.4.35.AppImage"
    appimage.write_text("#!/bin/sh\n")
    detected = platforms.detect(
        env={}, home=tmp_path / "home", system="linux", which=lambda name: None
    )
    assert appimage in detected.launcher_candidates


def test_windows_paths_and_portable(tmp_path: Path) -> None:
    local = tmp_path / "Local"
    roaming = tmp_path / "Roaming"
    program_files = tmp_path / "ProgramFiles"
    launcher = local / "Programs" / "Foremka" / "Foremka.exe"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("exe")
    (launcher.parent / "portable.txt").write_text("")
    env = {
        "APPDATA": str(roaming),
        "LOCALAPPDATA": str(local),
        "PROGRAMFILES": str(program_files),
    }
    detected = platforms.detect(env=env, home=tmp_path / "home", system="win32")

    assert detected.user_data_dir == launcher.parent / "data"
    assert detected.default_port == platforms.PORTABLE_PORT
    assert detected.portable is True
    assert detected.checkpoint_dir == local / "foremka-cad-mcp" / "checkpoints"
    assert detected.cache_dir == local / "foremka-cad-mcp" / "cache"


def test_windows_without_portable(tmp_path: Path) -> None:
    env = {
        "APPDATA": str(tmp_path / "Roaming"),
        "LOCALAPPDATA": str(tmp_path / "Local"),
        "PROGRAMFILES": str(tmp_path / "ProgramFiles"),
    }
    detected = platforms.detect(env=env, home=tmp_path / "home", system="win32")
    assert detected.user_data_dir == tmp_path / "Roaming" / "Foremka"
    assert detected.default_port == 47616
    assert detected.portable is False
    assert any("experimental" in note for note in detected.notes)


def test_darwin_paths(tmp_path: Path) -> None:
    detected = platforms.detect(env={}, home=tmp_path / "home", system="darwin")
    assert detected.user_data_dir == tmp_path / "home" / "Library" / "Application Support" / "Foremka"
    assert detected.checkpoint_dir == (
        tmp_path / "home" / "Library" / "Application Support" / "foremka-cad-mcp" / "checkpoints"
    )
    assert detected.cache_dir == tmp_path / "home" / "Library" / "Caches" / "foremka-cad-mcp"
    assert Path("/Applications/Foremka.app/Contents/MacOS/Foremka") in detected.launcher_candidates


def test_find_launcher_skips_directories(tmp_path: Path) -> None:
    directory = tmp_path / "launcher-dir"
    directory.mkdir()
    executable = Path(sys.executable)
    assert platforms.find_launcher([directory, executable]) == executable
    assert platforms.find_launcher([directory]) is None
    assert platforms.find_launcher([]) is None
