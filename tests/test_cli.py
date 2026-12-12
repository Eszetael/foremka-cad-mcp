from __future__ import annotations

import json
from pathlib import Path

from test_fmk_diff import build as build_fmk_with_state
from test_fmk_diff import state
from test_fmk_mesh import make_fmk, make_glb

from foremka_cad_mcp import __version__
from foremka_cad_mcp.cli import main


def test_version(capsys) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def test_unknown_command(capsys) -> None:
    assert main(["nope"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_fmk_info(tmp_path: Path, capsys) -> None:
    path = build_fmk_with_state(tmp_path / "a.fmk", state())
    assert main(["fmk", "info", str(path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["counts"]["features"] == 2


def test_fmk_textconv_is_deterministic(tmp_path: Path, capsys) -> None:
    path = build_fmk_with_state(tmp_path / "a.fmk", state())
    assert main(["fmk", "textconv", str(path)]) == 0
    first = capsys.readouterr().out
    assert main(["fmk", "textconv", str(path)]) == 0
    assert capsys.readouterr().out == first
    assert first.startswith("foremka-fmk format=1 schema=1")


def test_fmk_diff(tmp_path: Path, capsys) -> None:
    a = build_fmk_with_state(tmp_path / "a.fmk", state())
    changed = state()
    changed["features"][1]["params"]["radius"] = 5
    b = build_fmk_with_state(tmp_path / "b.fmk", changed)
    assert main(["fmk", "diff", str(a), str(b)]) == 0
    out = capsys.readouterr().out
    assert "params.radius: 3 -> 5" in out
    assert out.startswith("foremka .fmk diff")


def test_fmk_mesh(tmp_path: Path, capsys) -> None:
    source = make_fmk(
        tmp_path / "part.fmk",
        body_meshes={"body-1": {"glb": {"__blob__": 0}}},
        glb=make_glb(),
    )
    out = tmp_path / "part.stl"
    assert main(["fmk", "mesh", str(source), str(out)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["triangles"] == 1
    assert out.is_file()


def test_fmk_missing_file(tmp_path: Path, capsys) -> None:
    assert main(["fmk", "info", str(tmp_path / "missing.fmk")]) == 1
    assert "foremka-cad-mcp:" in capsys.readouterr().err
