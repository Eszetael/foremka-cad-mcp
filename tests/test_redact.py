from __future__ import annotations

import pytest

from foremka_cad_mcp.redact import redact


@pytest.mark.parametrize(
    "text",
    [
        "fml_abc-_9",
        "Bearer fml_abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG",
        "token=fml_abc-_9&other",
    ],
)
def test_redacts_tokens(text: str) -> None:
    assert "fml_" in text
    result = redact(text)
    assert "fml_abc" not in result
    assert "fml_***" in result


def test_redacts_every_occurrence() -> None:
    result = redact("a fml_one b fml_two c")
    assert result == "a fml_*** b fml_*** c"


def test_leaves_plain_text_alone() -> None:
    assert redact("no token here") == "no token here"


def test_does_not_match_bare_prefix() -> None:
    assert redact("fml_ alone") == "fml_ alone"
