from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from foremka_cad_mcp.fmk_diff import diff_fmk, render_diff, render_text


def state(**overrides) -> dict:
    base = {
        "features": [
            {
                "id": "feat-1",
                "label": "Prostopadłościan1",
                "kind": "box",
                "params": {"size": [10, 2, 10], "origin": [-5, -1, -5]},
                "resultBodyId": "body-1",
            },
            {
                "id": "feat-2",
                "label": "Zaokrąglenie2",
                "kind": "fillet",
                "params": {"radius": 3},
                "resultBodyId": "body-1",
            },
        ],
        "bodies": [
            {
                "id": "body-1",
                "label": "Bryła1",
                "featureId": "feat-2",
                "visible": True,
            }
        ],
        "parameters": [{"id": "par-1", "name": "w", "expression": "10"}],
        "materials": ["PLA"],
        "sketches": [],
    }
    base.update(overrides)
    return base


def build_manifest(
    path: Path, manifest: dict, blobs: dict[str, bytes] | None = None
) -> Path:
    members = {"manifest.json": json.dumps(manifest).encode("utf-8")}
    members.update(blobs or {"blobs/0.brep": b"CASCADE Topology V3\n"})
    files = {name: hashlib.sha256(data).hexdigest() for name, data in members.items()}
    members["integrity.json"] = json.dumps({"algorithm": "SHA-256", "files": files}).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def build(path: Path, document_state: dict, blobs: dict[str, bytes] | None = None) -> Path:
    manifest = {
        "fileFormatVersion": 1,
        "document": {
            "schemaVersion": 1,
            "id": "00000000-0000-4000-8000-000000000000",
            "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
            "state": document_state,
        },
    }
    return build_manifest(path, manifest, blobs)


def test_identical_files_have_empty_diff(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    b = build(tmp_path / "b.fmk", state())
    diff = diff_fmk(a, b)
    assert diff["summary"] == {
        "features_added": 0,
        "features_removed": 0,
        "features_changed": 0,
        "bodies_added": 0,
        "bodies_removed": 0,
        "bodies_changed": 0,
        "parameters_added": 0,
        "parameters_removed": 0,
        "parameters_changed": 0,
        "materials_changed": False,
        "sketches_delta": 0,
    }
    assert diff["features"]["changed"] == []


def test_feature_parameter_change(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state()
    changed["features"][1]["params"]["radius"] = 5
    b = build(tmp_path / "b.fmk", changed)

    diff = diff_fmk(a, b)

    assert diff["summary"]["features_changed"] == 1
    feature = diff["features"]["changed"][0]
    assert feature["id"] == "feat-2"
    assert feature["changes"] == [{"path": "params.radius", "a": 3, "b": 5}]


def test_feature_added_and_removed(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state()
    changed["features"] = [changed["features"][0], {"id": "feat-9", "label": "Otwór", "kind": "hole"}]
    b = build(tmp_path / "b.fmk", changed)

    diff = diff_fmk(a, b)

    assert diff["summary"]["features_added"] == 1
    assert diff["summary"]["features_removed"] == 1
    assert diff["features"]["added"][0]["id"] == "feat-9"
    assert diff["features"]["removed"][0]["id"] == "feat-2"


def test_body_visibility_change(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state()
    changed["bodies"][0]["visible"] = False
    b = build(tmp_path / "b.fmk", changed)

    diff = diff_fmk(a, b)

    assert diff["summary"]["bodies_changed"] == 1
    assert diff["bodies"]["changed"][0]["changes"] == [
        {"path": "visible", "a": True, "b": False}
    ]


def test_parameter_changes(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state(parameters=[{"id": "par-1", "name": "w", "expression": "20"}, {"id": "par-2", "name": "h", "expression": "5"}])
    b = build(tmp_path / "b.fmk", changed)

    diff = diff_fmk(a, b)

    assert diff["summary"]["parameters_changed"] == 1
    assert diff["summary"]["parameters_added"] == 1
    assert diff["parameters"]["changed"][0]["changes"] == [
        {"path": "expression", "a": "10", "b": "20"}
    ]


def test_materials_and_sketches(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state(materials=["PLA", "PETG"], sketches=[{"id": "sk-1"}])
    b = build(tmp_path / "b.fmk", changed)

    diff = diff_fmk(a, b)

    assert diff["summary"]["materials_changed"] is True
    assert diff["summary"]["sketches_delta"] == 1


def test_blob_changes_are_optional(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state(), {"blobs/0.brep": b"CASCADE Topology V3\nA"})
    b = build(tmp_path / "b.fmk", state(), {"blobs/0.brep": b"CASCADE Topology V3\nB", "blobs/1.bin": b"x"})

    without = diff_fmk(a, b)
    assert "blobs" not in without
    with_blobs = diff_fmk(a, b, include_blobs=True)
    assert with_blobs["blobs"] == {
        "added": ["blobs/1.bin"],
        "removed": [],
        "changed": ["blobs/0.brep"],
    }


def test_render_diff_is_deterministic_and_sorted(tmp_path: Path) -> None:
    a = build(tmp_path / "a.fmk", state())
    changed = state()
    changed["features"][1]["params"]["radius"] = 5
    changed["parameters"] = [{"id": "par-1", "name": "w", "expression": "20"}]
    b = build(tmp_path / "b.fmk", changed)

    first = render_diff(diff_fmk(a, b))
    second = render_diff(diff_fmk(a, b))

    assert first == second
    assert first.count("params.radius: 3 -> 5") == 1
    assert "expression: 10 -> 20" in first
    lines = first.splitlines()
    assert lines[0] == "foremka .fmk diff"
    assert any(line.startswith("summary:") for line in lines)


def test_render_text_contains_canonical_lines(tmp_path: Path) -> None:
    path = build(tmp_path / "a.fmk", state())
    text = render_text(path)
    assert text.startswith("foremka-fmk format=1 schema=1")
    assert "feat-1 kind=box" in text
    assert "body-1 label='Bryła1'" in text
    assert "w = 10" in text
    assert "blobs/0.brep" in text
    assert render_text(path) == text


def _large_feature() -> dict:
    return {
        "id": "feat-big",
        "label": "Sweep1",
        "params": {
            "kind": "sweep",
            "profile": [[index, index * 2, index * 3] for index in range(120)],
            "path": [[index, 0, 0] for index in range(30)],
        },
    }


def test_identical_large_feature_is_not_a_false_positive(tmp_path: Path) -> None:
    # >200 flattened keys: without the equality short-circuit this was reported as
    # changed+truncated even though nothing changed.
    feature = _large_feature()
    a = build(tmp_path / "a.fmk", state(features=[feature], bodies=[]))
    b = build(tmp_path / "b.fmk", state(features=[feature], bodies=[]))

    diff = diff_fmk(a, b)

    assert diff["summary"]["features_changed"] == 0
    assert diff["features"]["changed"] == []
    assert "truncated" not in json.dumps(diff["features"])


def test_real_foremka_layout_kind_saved_with_and_document_id(tmp_path: Path) -> None:
    state_a = {
        "documentId": "doc-real-1",
        "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
        "features": [
            {"id": "feat-1", "label": "Sweep1", "params": {"kind": "sweep", "angle": 10}}
        ],
        "bodies": [{"id": "body-1", "label": "Bryła1", "featureId": "feat-1", "visible": True}],
        "parameters": [],
        "materials": [],
        "sketches": [],
    }
    state_b = json.loads(json.dumps(state_a))
    state_b["features"][0]["params"]["angle"] = 20
    manifest_a = {"fileFormatVersion": 1, "document": {"schemaVersion": 1, "state": state_a}}
    manifest_b = {"fileFormatVersion": 1, "document": {"schemaVersion": 1, "state": state_b}}
    a = build_manifest(tmp_path / "a.fmk", manifest_a)
    b = build_manifest(tmp_path / "b.fmk", manifest_b)

    diff = diff_fmk(a, b)

    assert diff["summary"]["features_changed"] == 1
    changed = diff["features"]["changed"][0]
    assert changed["kind"] == "sweep"
    assert changed["changes"] == [{"path": "params.angle", "a": 10, "b": 20}]
    assert diff["savedWith"]["a"]["version"] == "0.4.35"
    rendered = render_diff(diff)
    assert "~ feat-1 sweep 'Sweep1'" in rendered
    assert "params.angle: 10 -> 20" in rendered

    text = render_text(a)
    assert "document: doc-real-1" in text
    assert "savedWith: " in text and "0.4.35" in text
    assert "kind=sweep" in text
