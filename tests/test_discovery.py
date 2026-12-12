from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from conftest import make_settings
from foremka_cad_mcp.discovery import (
    DEFAULT_PORT,
    DiscoveryError,
    Endpoint,
    _port_from_url,
    read_endpoint,
    settings_file,
    tcp_listening,
)

TOKEN = "fml_" + "a" * 43


def write_settings(user_data_dir: Path, payload: object) -> None:
    path = user_data_dir / "mcp-local.json"
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")


def test_settings_file_path(user_data_dir: Path) -> None:
    settings = make_settings(user_data_dir)
    assert settings_file(settings) == user_data_dir / "mcp-local.json"


def test_valid_file(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    endpoint = read_endpoint(make_settings(user_data_dir))
    assert endpoint == Endpoint(
        url="http://127.0.0.1:47616/api/mcp",
        token=TOKEN,
        port=47616,
        source="file",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"port": 80, "token": TOKEN},
        {"port": 70000, "token": TOKEN},
        {"port": "47616", "token": TOKEN},
        {"port": True, "token": TOKEN},
        {"port": 47616, "token": "fml_short"},
        {"port": 47616, "token": "abc_" + "a" * 43},
        {"port": 47616},
        {"token": TOKEN},
        {"port": 47616, "token": 12345},
        "not json",
        "[]",
        "",
    ],
)
def test_invalid_file_returns_none(user_data_dir: Path, payload: object) -> None:
    write_settings(user_data_dir, payload)
    assert read_endpoint(make_settings(user_data_dir)) is None


def test_missing_file_returns_none(user_data_dir: Path) -> None:
    assert read_endpoint(make_settings(user_data_dir)) is None


def test_env_override_precedence(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    settings = make_settings(
        user_data_dir,
        mcp_url="http://127.0.0.1:5555/api/mcp",
        mcp_token="fml_" + "b" * 43,
    )
    endpoint = read_endpoint(settings)
    assert endpoint is not None
    assert endpoint.url == "http://127.0.0.1:5555/api/mcp"
    assert endpoint.port == 5555
    assert endpoint.token == "fml_" + "b" * 43
    assert endpoint.source == "env"


def test_malformed_url_port_raises_discovery_error() -> None:
    with pytest.raises(DiscoveryError):
        _port_from_url("http://127.0.0.1:abc/api/mcp")


def test_malformed_url_is_treated_as_no_endpoint(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    settings = make_settings(
        user_data_dir,
        mcp_url="http://127.0.0.1:abc/api/mcp",
        mcp_token="fml_" + "b" * 43,
    )

    assert read_endpoint(settings) is None


def test_only_url_uses_file_token(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    settings = make_settings(user_data_dir, mcp_url="http://127.0.0.1:9999/api/mcp")
    endpoint = read_endpoint(settings)
    assert endpoint is not None
    assert endpoint.token == TOKEN
    assert endpoint.port == 9999


def test_only_token_uses_file_port(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    settings = make_settings(user_data_dir, mcp_token="fml_" + "c" * 43)
    endpoint = read_endpoint(settings)
    assert endpoint is not None
    assert endpoint.token == "fml_" + "c" * 43
    assert endpoint.port == 47616


def test_file_is_reread_every_call(user_data_dir: Path) -> None:
    write_settings(user_data_dir, {"port": 47616, "token": TOKEN})
    settings = make_settings(user_data_dir)
    assert read_endpoint(settings).port == 47616  # type: ignore[union-attr]
    write_settings(user_data_dir, {"port": 47617, "token": TOKEN})
    assert read_endpoint(settings).port == 47617  # type: ignore[union-attr]


def test_default_port_constant() -> None:
    assert DEFAULT_PORT == 47616


def test_tcp_listening_true_and_false() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert tcp_listening(port) is True
    finally:
        server.close()
    assert tcp_listening(port, timeout=0.1) is False
