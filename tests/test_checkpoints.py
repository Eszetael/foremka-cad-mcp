from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from helpers_v2 import body, call, context, install_status

from conftest import make_settings
from fake_foremka import FakeForemka, write_synthetic_fmk
from foremka_cad_mcp.checkpoints import CheckpointError, CheckpointStore, slugify


def test_slugify() -> None:
    assert slugify("Przed zmianą") == "przed-zmiana"
    assert slugify("  ") == "punkt"
    assert slugify("A" * 100).startswith("a" * 60)
    assert len(slugify("B" * 100)) <= 60


def test_path_for_uses_utc_timestamp(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", keep=5)
    path = store.path_for("Przed zmianą", now=datetime(2026, 12, 12, 18, 30, tzinfo=UTC))
    assert path.name == "20261212T183000Z-przed-zmiana.fmk"
    assert path.parent == tmp_path / "checkpoints"


def test_record_reads_counts(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints")
    path = store.path_for("test")
    write_synthetic_fmk(
        path,
        {
            "features": [{"id": "feat-1", "label": "Prostopadłościan1", "kind": "box"}],
            "bodies": [{"id": "body-1", "label": "Bryła1"}],
            "parameters": [{"id": "par-1", "name": "w", "expression": "60"}],
        },
    )
    record = store.record(path)

    assert record["id"] == path.stem
    assert record["bytes"] == path.stat().st_size
    assert len(record["sha256"]) == 64
    assert record["counts"] == {"features": 1, "bodies": 1, "parameters": 1}
    assert record["label"] == "test"
    assert record["created_at"].endswith("Z")


def test_prune_only_own_files(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", keep=2)
    store.ensure()
    foreign = store.directory / "notes.txt"
    foreign.write_text("keep me")
    for index in range(5):
        write_synthetic_fmk(store.path_for(f"p{index}", now=datetime(2026, 1, 1, 0, index, tzinfo=UTC)))

    removed = store.prune()

    assert len(removed) == 3
    assert foreign.is_file()
    assert sorted(path.name for path in store.directory.glob("*.fmk")) == [
        "20260101T000300Z-p3.fmk",
        "20260101T000400Z-p4.fmk",
    ]


def test_list_newest_first(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", keep=10)
    for index in range(3):
        write_synthetic_fmk(store.path_for(f"p{index}", now=datetime(2026, 1, 1, 0, index, tzinfo=UTC)))
    listing = store.list(limit=2)
    assert [entry["label"] for entry in listing] == ["p2", "p1"]


def test_resolve_by_id_and_path(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints")
    path = store.path_for("x")
    write_synthetic_fmk(path)
    assert store.resolve(path.stem) == path
    assert store.resolve(str(path)) == path
    try:
        store.resolve("missing")
    except CheckpointError as exc:
        assert exc.code == "checkpoint_not_found"
    else:  # pragma: no cover
        raise AssertionError("expected CheckpointError")


def test_restored_path(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints")
    path = store.restored_path("20260101T000000Z-x", now=datetime(2026, 1, 2, tzinfo=UTC))
    assert path.parent == tmp_path / "checkpoints" / "restored"
    assert path.name == "20260101T000000Z-x-20260102T000000Z.fmk"


def test_resolve_rejects_path_traversal(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints")
    store.ensure()
    outside = write_synthetic_fmk(tmp_path / "outside.fmk")

    for reference in ("../outside", "..\\outside", "sub/../outside", "..", "."):
        with pytest.raises(CheckpointError) as excinfo:
            store.resolve(reference)
        assert excinfo.value.code == "checkpoint_not_found"

    # An absolute path is an explicit caller decision and stays supported.
    assert store.resolve(str(outside)) == outside


async def test_checkpoint_tool_creates_and_lists(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_checkpoint", {"label": "Przed zmianą"})
        assert result.isError is False, payload
        assert payload["ok"] is True
        path = Path(payload["path"])
        assert path.is_file()
        assert path.name.endswith("-przed-zmiana.fmk")
        if sys.platform != "win32":
            assert (os.stat(path).st_mode & 0o777) == 0o600
        assert payload["counts"] == {"features": 0, "bodies": 0, "parameters": 0}

        listed, listing = await call(ctx, "foremka_checkpoints", {})
        assert listed.isError is False
        assert len(listing["checkpoints"]) == 1
        assert listing["checkpoints"][0]["id"] == payload["id"]


async def test_checkpoint_tool_prunes(settings, fake_foremka: FakeForemka) -> None:
    install_status(fake_foremka, bodies=[body("Bryła1", [10, 2, 10])])
    settings = make_settings(settings.user_data_dir, checkpoint_keep=2)
    async with context(settings) as ctx:
        for index in range(4):
            await call(ctx, "foremka_checkpoint", {"label": f"p{index}"})
        _, listing = await call(ctx, "foremka_checkpoints", {"limit": 10})
    assert len(listing["checkpoints"]) == 2


async def test_checkpoint_rejects_long_label(settings, fake_foremka: FakeForemka) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_checkpoint", {"label": "x" * 61})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_checkpoint_surfaces_save_errors(settings, fake_foremka: FakeForemka) -> None:
    fake_foremka.set_json("save_project", {"ok": False, "error": "disk full"})
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_checkpoint", {})
    assert result.isError is True
    assert payload["error"] == "checkpoint_failed"
    assert "disk full" in payload["message"]


async def test_checkpoints_are_offline(settings, fake_foremka: FakeForemka) -> None:
    # Listing never calls the upstream: it reads the local store only.
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_checkpoints", {})
    assert result.isError is False
    assert payload["checkpoints"] == []
    assert fake_foremka.requests_for("tools/call") == []
