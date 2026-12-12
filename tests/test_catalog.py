from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from conftest import make_settings
from foremka_cad_mcp import catalog_cache
from foremka_cad_mcp.catalog import (
    REFERENCE_LANGUAGES,
    UPSTREAM_TOOL_NAMES,
    Catalog,
)


def synthetic_tools() -> list[dict]:
    return json.loads(
        (Path(__file__).parent / "fixtures" / "upstream_tools_synthetic.json").read_text(
            encoding="utf-8"
        )
    )["tools"]


def test_placeholder_lists_the_24_names(tmp_path: Path) -> None:
    catalog = Catalog.placeholder()
    assert catalog.source == "placeholder"
    assert len(catalog.tools) == 24
    assert catalog.names == set(UPSTREAM_TOOL_NAMES)
    assert len(REFERENCE_LANGUAGES) == 11
    tool = catalog.get("status")
    assert tool is not None
    assert tool.inputSchema == {"type": "object", "additionalProperties": True}
    assert "start Foremka" in (tool.description or "")


def test_from_cache_without_cache_is_placeholder(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    assert Catalog.from_cache(settings).source == "placeholder"


def test_cache_roundtrip(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    payload = {
        "version": "0.4.35",
        "tools": synthetic_tools(),
        "instructions": "Cached runtime text.",
    }
    path = catalog_cache.save_cached(settings, "0.4.35", payload)

    assert path.is_file()
    if sys.platform != "win32":
        assert (os.stat(path).st_mode & 0o777) == 0o600
    assert path.read_text(encoding="utf-8")

    catalog = Catalog.from_cache(settings)
    assert catalog.source == "cache"
    assert catalog.version == "0.4.35"
    assert len(catalog.tools) == 24
    assert catalog.instructions == "Cached runtime text."


def test_latest_cache_wins(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    older = {"version": "0.4.34", "tools": synthetic_tools(), "instructions": "old"}
    newer = {"version": "0.4.35", "tools": synthetic_tools(), "instructions": "new"}
    catalog_cache.save_cached(settings, "0.4.34", older)
    newer_path = catalog_cache.save_cached(settings, "0.4.35", newer)
    older_path = settings.cache_dir / "catalog-0.4.34.json"
    os.utime(older_path, (1_700_000_000, 1_700_000_000))
    os.utime(newer_path, (1_700_000_100, 1_700_000_100))

    catalog = Catalog.from_cache(settings)
    assert catalog.instructions == "new"
    assert catalog.version == "0.4.35"


def test_invalid_cache_is_ignored(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    settings.cache_dir.mkdir(parents=True, exist_ok=True)
    (settings.cache_dir / "catalog-broken.json").write_text("{not json", encoding="utf-8")
    assert Catalog.from_cache(settings).source == "placeholder"


def test_cache_payload_is_redacted(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    token = "fml_" + "b" * 43
    payload = {
        "version": "0.4.35",
        "tools": synthetic_tools(),
        "instructions": f"never print {token}",
        "nested": {"token": token},
    }
    path = catalog_cache.save_cached(settings, "0.4.35", payload)
    text = path.read_text(encoding="utf-8")
    assert token not in text
    assert "fml_***" in text


def test_update_from_live_detects_change() -> None:
    catalog = Catalog.placeholder()
    assert catalog.update_from_live(synthetic_tools(), "live text") is True
    assert catalog.source == "live"
    assert catalog.instructions == "live text"
    assert catalog.update_from_live(synthetic_tools(), None) is False


def test_upstream_foremka_prefixed_tools_are_dropped() -> None:
    catalog = Catalog.placeholder()
    live = synthetic_tools()
    live.append(
        {
            "name": "foremka_connection",
            "description": "collision",
            "inputSchema": {"type": "object", "properties": {}},
        }
    )
    catalog.update_from_live(live, None)
    assert "foremka_connection" not in catalog.names
    assert len(catalog.tools) == 24


def test_invalid_tool_definition_is_skipped() -> None:
    catalog = Catalog.placeholder()
    live = synthetic_tools()
    live.append({"description": "no name"})
    catalog.update_from_live(live, None)
    assert len(catalog.tools) == 24


def test_store_writes_the_cache(tmp_path: Path) -> None:
    settings = make_settings(tmp_path / "Foremka")
    catalog = Catalog.placeholder()
    catalog.update_from_live(synthetic_tools(), "text")
    path = catalog.store(settings, "0.4.35", synthetic_tools())
    assert Path(path).is_file()
    assert catalog.version == "0.4.35"
    assert Catalog.from_cache(settings).version == "0.4.35"
