from __future__ import annotations

import hashlib
import json
from pathlib import Path

from helpers_v2 import body, call, context, install_status

from fake_foremka import FakeForemka, write_synthetic_fmk
from foremka_cad_mcp.checks import PRINTERS


def install_pack_fake(fake: FakeForemka) -> None:
    install_status(fake, bodies=[body("Bryła1", [60, 8, 40], volume=18_509.88, mass=22.9)])
    fake.set_json(
        "measure",
        {
            "bodies": [
                {"name": "Bryła1", "size": [60, 8, 40], "volume": 18_509.88, "area": 6437.59, "mass": 22.9}
            ]
        },
    )
    fake.set_json(
        "history",
        {
            "operations": [
                {"id": "feat-1", "name": "Prostopadłościan1", "kind": "box"},
                {"id": "feat-2", "name": "Zaokrąglenie2", "kind": "fillet"},
            ]
        },
    )


async def test_release_pack_writes_everything(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    install_pack_fake(fake_foremka)
    out_dir = tmp_path / "pack"

    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_release_pack",
            {
                "out_dir": str(out_dir),
                "name": "Część A",
                "formats": ["step", "stl"],
                "include_fmk": True,
                "include_views": True,
            },
        )

    assert result.isError is False, payload
    names = {item["name"] for item in payload["files"]}
    assert names == {"czesc-a.step", "czesc-a.stl", "czesc-a.fmk", "views.png", "raport.md"}
    assert (out_dir / "manifest.json").is_file()
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["tool"] == "foremka-cad-mcp"
    assert manifest["foremka_version"] == "0.4.35"
    for item in manifest["files"]:
        data = (out_dir / item["name"]).read_bytes()
        assert len(data) == item["bytes"]
        assert hashlib.sha256(data).hexdigest() == item["sha256"]
    report = (out_dir / "raport.md").read_text(encoding="utf-8")
    assert "# Paczka wydawnicza: Część A" in report
    assert "Bryła1" in report
    assert "Prostopadłościan1" in report
    assert "SHA-256" in report
    assert payload["report"] == "raport.md"


async def test_release_pack_refuses_non_empty_dir_without_overwrite(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    install_pack_fake(fake_foremka)
    out_dir = tmp_path / "pack"
    out_dir.mkdir()
    (out_dir / "old.txt").write_text("x")

    async with context(settings) as ctx:
        result, payload = await call(
            ctx, "foremka_release_pack", {"out_dir": str(out_dir), "name": "x"}
        )

    assert result.isError is True
    assert payload["error"] == "invalid_arguments"
    assert "overwrite" in payload["message"]


async def test_release_pack_overwrite_true(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    install_pack_fake(fake_foremka)
    out_dir = tmp_path / "pack"
    out_dir.mkdir()
    (out_dir / "old.txt").write_text("x")

    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_release_pack",
            {"out_dir": str(out_dir), "name": "x", "formats": ["stl"], "overwrite": True},
        )
    assert result.isError is False, payload
    assert (out_dir / "old.txt").is_file()
    assert (out_dir / "x.stl").is_file()


async def test_release_pack_requires_absolute_dir(settings, fake_foremka: FakeForemka) -> None:
    async with context(settings) as ctx:
        result, payload = await call(ctx, "foremka_release_pack", {"out_dir": "rel", "name": "x"})
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


async def test_release_pack_rejects_unknown_format(settings, fake_foremka: FakeForemka) -> None:
    install_pack_fake(fake_foremka)
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_release_pack",
            {"out_dir": str(settings.user_data_dir.parent / "out"), "name": "x", "formats": ["dxf"]},
        )
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"


def test_printer_presets_are_documented() -> None:
    assert "bambu_x1c" in PRINTERS
    assert "prusa_mini" in PRINTERS
    assert len(PRINTERS) == 8


async def test_release_pack_renders_the_parameter_table(
    settings, fake_foremka: FakeForemka, tmp_path: Path
) -> None:
    install_pack_fake(fake_foremka)
    fake_foremka.fmk_writer = lambda path, arguments: write_synthetic_fmk(
        path,
        {
            "parameters": [
                {"id": "par-width", "name": "width", "expression": "60"},
                {"id": "par-height", "name": "height", "expression": "8"},
            ]
        },
    )
    out_dir = tmp_path / "pack"

    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_release_pack",
            {
                "out_dir": str(out_dir),
                "name": "parametry",
                "formats": ["stl"],
                "include_fmk": True,
                "include_views": False,
            },
        )

    assert result.isError is False, payload
    report = (out_dir / "raport.md").read_text(encoding="utf-8")
    assert "## Parametry" in report
    assert "| Parametr | Wyrażenie | Wartość |" in report
    assert "| width | 60 |" in report
    assert "| height | 8 |" in report
    assert "brak parametrów" not in report
