from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from foremka_cad_mcp import config
from foremka_cad_mcp.config import Settings


@pytest.mark.skipif(sys.platform != "linux", reason="XDG paths are Linux-specific")
def test_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "find_launcher", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)

    settings = Settings.from_env({})

    assert settings.user_data_dir == tmp_path / ".config" / "Foremka"
    assert settings.launcher is None
    assert settings.extra_args == ()
    assert settings.background_flags is True
    assert settings.cdp_port is None
    assert settings.dismiss_welcome is True
    assert settings.mcp_url is None
    assert settings.mcp_token is None
    assert settings.autostart is True
    assert settings.start_timeout_s == 60
    assert settings.call_timeout_s == 300
    assert settings.launch_log == tmp_path / ".local" / "state" / "foremka-cad-mcp" / "foremka.log"
    assert settings.log_level == "WARNING"


def test_env_overrides(tmp_path: Path) -> None:
    launcher = tmp_path / "launcher.sh"
    launcher.write_text("#!/bin/sh\n")
    env = {
        "FOREMKA_USER_DATA": str(tmp_path / "udd"),
        "FOREMKA_LAUNCHER": str(launcher),
        "FOREMKA_EXTRA_ARGS": "--flag 'two words'",
        "FOREMKA_BACKGROUND_FLAGS": "0",
        "FOREMKA_CDP_PORT": "9333",
        "FOREMKA_DISMISS_WELCOME": "false",
        "FOREMKA_MCP_URL": "http://127.0.0.1:1234/api/mcp",
        "FOREMKA_MCP_TOKEN": "fml_x",
        "FOREMKA_AUTOSTART": "no",
        "FOREMKA_START_TIMEOUT_S": "12.5",
        "FOREMKA_CALL_TIMEOUT_S": "9",
        "FOREMKA_MCP_LOG_LEVEL": "debug",
    }

    settings = Settings.from_env(env)

    assert settings.user_data_dir == tmp_path / "udd"
    assert settings.launcher == launcher
    assert settings.extra_args == ("--flag", "two words")
    assert settings.background_flags is False
    assert settings.cdp_port == 9333
    assert settings.dismiss_welcome is False
    assert settings.mcp_url == "http://127.0.0.1:1234/api/mcp"
    assert settings.mcp_token == "fml_x"
    assert settings.autostart is False
    assert settings.start_timeout_s == 12.5
    assert settings.call_timeout_s == 9.0
    assert settings.log_level == "DEBUG"


@pytest.mark.skipif(sys.platform != "linux", reason="XDG paths are Linux-specific")
def test_xdg_directories(tmp_path: Path) -> None:
    env = {
        "XDG_CONFIG_HOME": str(tmp_path / "cfg"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }

    settings = Settings.from_env(env)

    assert settings.user_data_dir == tmp_path / "cfg" / "Foremka"
    assert settings.launch_log == tmp_path / "state" / "foremka-cad-mcp" / "foremka.log"


@pytest.mark.skipif(sys.platform != "linux", reason="XDG paths are Linux-specific")
def test_default_dirs_read_the_given_env(tmp_path: Path) -> None:
    env = {"XDG_CONFIG_HOME": str(tmp_path / "cfg"), "XDG_STATE_HOME": str(tmp_path / "state")}

    assert config.default_user_data_dir(env) == tmp_path / "cfg" / "Foremka"
    assert config.default_launch_log(env) == tmp_path / "state" / "foremka-cad-mcp" / "foremka.log"


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", "", "No"])
def test_autostart_false_values(value: str) -> None:
    assert Settings.from_env({"FOREMKA_AUTOSTART": value}).autostart is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "whatever"])
def test_autostart_true_values(value: str) -> None:
    assert Settings.from_env({"FOREMKA_AUTOSTART": value}).autostart is True


@pytest.mark.parametrize("variable", ["FOREMKA_START_TIMEOUT_S", "FOREMKA_CALL_TIMEOUT_S"])
def test_invalid_number_names_the_variable(variable: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        Settings.from_env({variable: "soon"})
    assert variable in str(excinfo.value)


@pytest.mark.parametrize("value", ["0", "-1", "-0.5", "nan", "inf", "-inf", "NaN", "Infinity"])
def test_non_positive_or_non_finite_timeouts_are_rejected(value: str) -> None:
    with pytest.raises(ValueError) as excinfo:
        Settings.from_env({"FOREMKA_CALL_TIMEOUT_S": value})
    assert "FOREMKA_CALL_TIMEOUT_S" in str(excinfo.value)


def test_launcher_fallback_skips_directories(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    directory = tmp_path / "launcher-dir"
    directory.mkdir()
    executable = tmp_path / "launcher"
    executable.write_text("#!/bin/sh\n")
    executable.chmod(0o755)

    monkeypatch.setattr(config, "launcher_candidates", lambda: [directory, executable])

    assert config.find_launcher() == executable


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has no POSIX execute bit for regular files"
)
def test_launcher_fallback_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    missing = tmp_path / "missing-launcher"
    not_executable = tmp_path / "not-executable"
    not_executable.write_text("x")
    executable = tmp_path / "launcher"
    executable.write_text("#!/bin/sh\n")
    executable.chmod(0o755)
    later = tmp_path / "later"
    later.write_text("#!/bin/sh\n")
    later.chmod(0o755)

    monkeypatch.setattr(
        config,
        "launcher_candidates",
        lambda: [missing, None, not_executable, executable, later],
    )

    assert config.find_launcher() == executable


def test_launcher_fallback_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "launcher_candidates", lambda: [None, tmp_path / "nope"])
    assert config.find_launcher() is None


def test_explicit_launcher_wins(tmp_path: Path) -> None:
    explicit = tmp_path / "custom"
    settings = Settings.from_env({"FOREMKA_LAUNCHER": str(explicit), "FOREMKA_USER_DATA": str(tmp_path)})
    assert settings.launcher == explicit


@pytest.mark.skipif(sys.platform != "linux", reason="XDG paths are Linux-specific")
def test_default_user_data_dir_uses_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config.default_user_data_dir() == Path(tmp_path) / ".config" / "Foremka"


def test_debug_port_read_from_extra_args(tmp_path: Path) -> None:
    settings = Settings.from_env(
        {
            "FOREMKA_EXTRA_ARGS": "--remote-debugging-port=9444",
            "FOREMKA_USER_DATA": str(tmp_path),
        }
    )
    assert settings.cdp_port == 9444


def test_invalid_cdp_port_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as excinfo:
        Settings.from_env({"FOREMKA_CDP_PORT": "nope", "FOREMKA_USER_DATA": str(tmp_path)})
    assert "FOREMKA_CDP_PORT" in str(excinfo.value)


def test_environment_is_not_mutated() -> None:
    before = dict(os.environ)
    Settings.from_env()
    assert dict(os.environ) == before
