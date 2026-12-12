from __future__ import annotations

import struct
from pathlib import Path

import pytest

from foremka_cad_mcp import cdp


def test_notches_for_zoom_rounds_and_clamps() -> None:
    assert cdp.notches_for_zoom(1.1) == 1
    assert cdp.notches_for_zoom(1.0) == 1
    assert cdp.notches_for_zoom(0.5) < 0
    assert cdp.notches_for_zoom(1000) == 40
    assert cdp.notches_for_zoom(0.0001) == -40


@pytest.mark.parametrize("factor", [0, -1, float("nan"), float("inf")])
def test_notches_for_zoom_rejects_bad_factors(factor: float) -> None:
    with pytest.raises(cdp.CdpError):
        cdp.notches_for_zoom(factor)


def test_resolve_port_reads_devtools_active_port(tmp_path: Path) -> None:
    (tmp_path / "DevToolsActivePort").write_text("9444\n/devtools/browser/x\n", encoding="utf-8")
    assert cdp.resolve_port(0, tmp_path) == 9444
    assert cdp.resolve_port(9333, tmp_path) == 9333
    assert cdp.resolve_port(None, tmp_path) is None


def test_resolve_port_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(cdp.CdpError):
        cdp.resolve_port(0, tmp_path)


def test_masked_frame_roundtrip() -> None:
    payload = b'{"id": 1, "method": "Runtime.evaluate"}'
    frame = cdp._encode_frame(payload)
    first, second = frame[0], frame[1]
    assert first & 0x0F == 0x1
    assert second & 0x80  # client frames are masked
    length = second & 0x7F
    assert length == len(payload)
    mask = frame[2:6]
    masked = frame[6:]
    decoded = bytes(byte ^ mask[index % 4] for index, byte in enumerate(masked))
    assert decoded == payload


def test_large_frame_uses_extended_length() -> None:
    payload = b"x" * 200
    frame = cdp._encode_frame(payload)
    assert frame[1] & 0x7F == 126
    assert struct.unpack(">H", frame[2:4])[0] == 200
