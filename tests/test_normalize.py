from __future__ import annotations

import json

from foremka_cad_mcp.normalize import normalize_is_error


def result(payload, *, is_error=None):
    data = {"content": [{"type": "text", "text": json.dumps(payload)}]}
    if is_error is not None:
        data["isError"] = is_error
    return data


def test_ok_false_becomes_error() -> None:
    assert normalize_is_error(result({"ok": False, "error": "boom"})) is True


def test_error_only_key_becomes_error() -> None:
    assert normalize_is_error(result({"error": 'nie ma bryły "Body1"'})) is True


def test_still_running_is_not_an_error() -> None:
    assert normalize_is_error(result({"ok": False, "stillRunning": True, "call": "c1"})) is False


def test_explicit_is_error_is_preserved() -> None:
    assert normalize_is_error(result({"ok": True}, is_error=True)) is True
    assert normalize_is_error(result({"ok": False, "error": "x"}, is_error=False)) is False


def test_ok_without_is_error_stays_success() -> None:
    assert normalize_is_error(result({"ok": True, "bodies": []})) is False


def test_unparseable_text_stays_success() -> None:
    assert normalize_is_error({"content": [{"type": "text", "text": "not json"}]}) is False


def test_error_key_with_other_keys_is_not_normalised() -> None:
    # Only the bare {"error": …} shape is treated as an error.
    assert normalize_is_error(result({"error": "x", "ok": True})) is False
