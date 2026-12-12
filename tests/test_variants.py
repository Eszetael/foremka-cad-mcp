from __future__ import annotations

import csv
from pathlib import Path

import pytest
from helpers_v2 import body, call, context

from fake_foremka import FakeForemka, write_synthetic_fmk
from foremka_cad_mcp import tools_v2


class VariantFake:
    def __init__(self, fake: FakeForemka, initial: dict[str, str], fail: set[str] | None = None) -> None:
        self.fake = fake
        self.current = dict(initial)
        self.fail = fail or set()
        self.set_calls: list[tuple[str, str]] = []
        fake.fmk_writer = self._write_fmk
        fake.set_json_callable("status", self._status)
        fake.set_json_callable("set_parameter", self._set_parameter)
        fake.set_json_callable("measure", self._measure)
        fake.set_json_callable("history", lambda arguments: {"ok": True, "operations": []})

    def _write_fmk(self, path: Path, arguments: dict) -> None:
        write_synthetic_fmk(
            path,
            {
                "parameters": [
                    {"id": f"par-{name}", "name": name, "expression": expression}
                    for name, expression in self.current.items()
                ]
            },
        )

    def _status(self, arguments: dict) -> dict:
        return {
            "connected": True,
            "project": "part",
            "bodies": [body("Bryła1", [float(self.current.get("w", 10)), 8, 40])],
            "version": {"build": "0.4.35"},
            "parameters": [
                {"id": f"par-{name}", "name": name, "expression": expression}
                for name, expression in self.current.items()
            ],
        }

    def _set_parameter(self, arguments: dict) -> dict:
        name = str(arguments.get("name"))
        expression = str(arguments.get("expression"))
        self.set_calls.append((name, expression))
        if f"{name}={expression}" in self.fail:
            return {"ok": False, "error": "parameter rejected"}
        self.current[name] = expression
        return {"ok": True}

    def _measure(self, arguments: dict) -> dict:
        width = float(self.current.get("w", 10))
        volume = width * 8 * 40
        return {"bodies": [body("Bryła1", [width, 8, 40], volume=volume)]}


async def test_matrix_expansion_and_restore(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    harness = VariantFake(fake_foremka, {"w": "10", "h": "5"})
    out_dir = tmp_path / "variants"

    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "matrix": {"w": ["20", "30"]},
                "out_dir": str(out_dir),
                "formats": ["step"],
            },
        )

    assert result.isError is False, payload
    assert len(payload["variants"]) == 2
    assert [variant["ok"] for variant in payload["variants"]] == [True, True]
    assert harness.current == {"w": "10", "h": "5"}  # restored
    assert payload["restored"] is True
    assert payload["checkpoint"]["id"].endswith("-przed-wariantami")
    assert (out_dir / "01-w-20" / "w-20.step").is_file()
    assert (out_dir / "02-w-30" / "w-30.step").is_file()
    assert (out_dir / "manifest.json").is_file()

    with (out_dir / "bom.csv").open(encoding="utf-8") as handle:
        rows = list(csv.reader(handle, delimiter=";"))
    assert rows[0] == ["variant", "param", "size_x", "size_y", "size_z", "volume_mm3", "mass_g", "files"]
    assert rows[1][0] == "1"
    assert "w=20" in rows[1][1]


async def test_variants_list_and_unknown_parameter(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "variants": [{"w": "20"}, {"nope": "3"}],
                "out_dir": str(tmp_path / "v"),
                "formats": ["stl"],
            },
        )
    assert result.isError is True
    assert payload["error"] == "no_parameters"
    assert "nope" in payload["message"]


async def test_no_parameters_refused(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    VariantFake(fake_foremka, {})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx, "foremka_export_variants", {"matrix": {"w": ["20"]}, "out_dir": str(tmp_path / "v")}
        )
    assert result.isError is True
    assert payload["error"] == "no_parameters"
    assert payload["checkpoint"]["id"].endswith("-przed-wariantami")


async def test_too_many_variants(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "matrix": {"w": [str(value) for value in range(10)]},
                "out_dir": str(tmp_path / "v"),
                "max_variants": 3,
            },
        )
    assert result.isError is True
    assert payload["error"] == "too_many_variants"


async def test_failed_variant_continues_and_restores(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    harness = VariantFake(fake_foremka, {"w": "10"}, fail={"w=30"})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "matrix": {"w": ["20", "30", "40"]},
                "out_dir": str(tmp_path / "v"),
                "formats": ["stl"],
            },
        )
    assert result.isError is False, payload
    assert [variant["ok"] for variant in payload["variants"]] == [True, False, True]
    assert payload["variants"][1]["error"] == "foremka_error"
    assert harness.current == {"w": "10"}
    assert payload["restored"] is True


async def test_restore_runs_when_second_variant_raises(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch
) -> None:
    harness = VariantFake(fake_foremka, {"w": "10"})
    async with context(settings) as ctx:
        real_call = ctx.upstream.call_tool
        calls = {"count": 0}

        async def flaky(name: str, arguments: dict, **kwargs):
            if name == "measure":
                calls["count"] += 1
                if calls["count"] == 2:
                    raise RuntimeError("simulated crash")
            return await real_call(name, arguments, **kwargs)

        monkeypatch.setattr(ctx.upstream, "call_tool", flaky)
        with pytest.raises(RuntimeError):
            await call(
                ctx,
                "foremka_export_variants",
                {"matrix": {"w": ["20", "30"]}, "out_dir": str(tmp_path / "v")},
            )
    assert harness.current == {"w": "10"}
    assert harness.set_calls[-1] == ("w", "10")


async def test_restore_incomplete_is_reported(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    # Fail every attempt to restore the original "10".
    harness = VariantFake(fake_foremka, {"w": "10"}, fail={"w=10"})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {"matrix": {"w": ["20"]}, "out_dir": str(tmp_path / "v")},
        )
    assert result.isError is True
    assert payload["error"] == "restore_incomplete"
    assert payload["checkpoint"]["id"].endswith("-przed-wariantami")
    assert payload["restore_errors"] == ["w"]
    assert harness.current["w"] == "20"


async def test_stop_on_error_stops_the_loop(settings, fake_foremka: FakeForemka, tmp_path: Path) -> None:
    VariantFake(fake_foremka, {"w": "10"}, fail={"w=20"})
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "matrix": {"w": ["20", "30"]},
                "out_dir": str(tmp_path / "v"),
                "stop_on_error": True,
            },
        )
    assert result.isError is False
    assert len(payload["variants"]) == 1
    assert payload["variants"][0]["ok"] is False


def _non_empty_dir(tmp_path: Path) -> Path:
    out_dir = tmp_path / "existing"
    out_dir.mkdir()
    (out_dir / "old.txt").write_text("keep", encoding="utf-8")
    return out_dir


async def test_variants_non_empty_out_dir_without_elicitation_is_rejected(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch
) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    out_dir = _non_empty_dir(tmp_path)

    async def no_answer(ctx, message):
        return None

    monkeypatch.setattr(tools_v2, "confirm", no_answer)
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {"matrix": {"w": ["20"]}, "out_dir": str(out_dir)},
        )
    assert result.isError is True
    assert payload["error"] == "invalid_arguments"
    assert "overwrite" in payload["message"]


async def test_variants_non_empty_out_dir_declined(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch
) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    out_dir = _non_empty_dir(tmp_path)

    async def decline(ctx, message):
        return False

    monkeypatch.setattr(tools_v2, "confirm", decline)
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {"matrix": {"w": ["20"]}, "out_dir": str(out_dir)},
        )
    assert result.isError is True
    assert payload["error"] == "declined_by_user"


async def test_variants_non_empty_out_dir_accepted(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch
) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    out_dir = _non_empty_dir(tmp_path)

    async def accept(ctx, message):
        return True

    monkeypatch.setattr(tools_v2, "confirm", accept)
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {"matrix": {"w": ["20"]}, "out_dir": str(out_dir), "formats": ["stl"]},
        )
    assert result.isError is False, payload
    assert payload["restored"] is True
    assert (out_dir / "old.txt").is_file()


async def test_variants_overwrite_skips_the_confirmation(
    settings, fake_foremka: FakeForemka, tmp_path: Path, monkeypatch
) -> None:
    VariantFake(fake_foremka, {"w": "10"})
    out_dir = _non_empty_dir(tmp_path)

    async def must_not_ask(ctx, message):
        raise AssertionError("confirm must not be called with overwrite=true")

    monkeypatch.setattr(tools_v2, "confirm", must_not_ask)
    async with context(settings) as ctx:
        result, payload = await call(
            ctx,
            "foremka_export_variants",
            {
                "matrix": {"w": ["20"]},
                "out_dir": str(out_dir),
                "formats": ["stl"],
                "overwrite": True,
            },
        )
    assert result.isError is False, payload
