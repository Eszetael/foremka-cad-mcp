from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

import foremka_cad_mcp.fmk as fmk_module
from foremka_cad_mcp.fmk import FmkError, inspect_fmk

BREP = b"CASCADE Topology V3\n1\n2\n0\n"
GLTF = b"glTF\x02\x00\x00\x00" + b"\x00" * 20
BINARY = b"\x00\x01\x02\x03binary"


def document() -> dict:
    return {
        "fileFormatVersion": 1,
        "document": {
            "schemaVersion": 1,
            "id": "612568ba-0000-4000-8000-000000000000",
            "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
            "state": {
                "features": [
                    {
                        "id": "feat-1",
                        "label": "Prostopadłościan1",
                        "kind": "box",
                        "suppressed": False,
                        "resultBodyId": "body-1",
                    },
                    {
                        "id": "feat-2",
                        "label": "Zaokrąglenie2",
                        "kind": "fillet",
                        "suppressed": False,
                        "resultBodyId": "body-2",
                    },
                    {
                        "id": "feat-3",
                        "label": "Otwór3",
                        "kind": "hole",
                        "suppressed": True,
                        "resultBodyId": "body-3",
                    },
                ],
                "bodies": [
                    {
                        "id": "body-1",
                        "label": "Bryła1",
                        "featureId": "feat-1",
                        "visible": True,
                        "consumedByFeatureId": "feat-2",
                    },
                    {
                        "id": "body-2",
                        "label": "Bryła2",
                        "featureId": "feat-2",
                        "visible": True,
                        "consumedByFeatureId": "feat-3",
                    },
                    {
                        "id": "body-3",
                        "label": "Bryła3",
                        "featureId": "feat-3",
                        "visible": True,
                    },
                ],
                "sketches": [],
                "parameters": [{"id": "par-1", "name": "width", "expression": "60"}],
                "materials": [],
                "components": [],
            },
        },
    }


def build_fmk(
    path: Path,
    *,
    manifest: dict | None = None,
    include_manifest: bool = True,
    tamper: bool = False,
    include_integrity: bool = True,
    ghost_member: bool = False,
) -> Path:
    members: dict[str, bytes] = {}
    if include_manifest:
        members["manifest.json"] = json.dumps(manifest or document()).encode("utf-8")
    members["blobs/0.brep"] = BREP
    members["blobs/1.mesh"] = GLTF
    members["blobs/2.bin"] = BINARY
    files = {name: hashlib.sha256(data).hexdigest() for name, data in members.items()}
    if tamper:
        files["blobs/0.brep"] = hashlib.sha256(b"something else").hexdigest()
    if ghost_member:
        files["blobs/ghost.brep"] = "0" * 64
    if include_integrity:
        members["integrity.json"] = json.dumps({"algorithm": "SHA-256", "files": files}).encode("utf-8")
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_inspect_summary(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "part.fmk")

    result = inspect_fmk(path)

    assert result["ok"] is True
    assert result["fileFormatVersion"] == 1
    assert result["schemaVersion"] == 1
    assert result["documentId"] == "612568ba-0000-4000-8000-000000000000"
    assert result["savedWith"] == {
        "app": "desktop",
        "version": "0.4.35",
        "channel": "stable",
    }
    assert result["counts"] == {
        "features": 3,
        "bodies": 3,
        "sketches": 0,
        "parameters": 1,
        "materials": 0,
        "components": 0,
    }
    assert result["features"][0] == {
        "id": "feat-1",
        "label": "Prostopadłościan1",
        "kind": "box",
        "suppressed": False,
        "resultBodyId": "body-1",
    }
    assert result["features"][2]["suppressed"] is True
    assert result["features_truncated"] is False
    assert result["bodies"][0]["consumedByFeatureId"] == "feat-2"
    assert result["parameters"] == [{"id": "par-1", "name": "width", "expression": "60"}]
    assert result["integrity"] == {
        "ok": True,
        "algorithm": "SHA-256",
        "mismatches": [],
        "missing": [],
    }


def test_blob_kinds(tmp_path: Path) -> None:
    result = inspect_fmk(build_fmk(tmp_path / "part.fmk"))
    kinds = {blob["name"]: blob["kind"] for blob in result["blobs"]}
    assert kinds == {
        "blobs/0.brep": "brep_text",
        "blobs/1.mesh": "gltf",
        "blobs/2.bin": "binary",
    }
    sizes = {blob["name"]: blob["bytes"] for blob in result["blobs"]}
    assert sizes["blobs/0.brep"] == len(BREP)


def test_max_features_truncates(tmp_path: Path) -> None:
    result = inspect_fmk(build_fmk(tmp_path / "part.fmk"), max_features=1)
    assert len(result["features"]) == 1
    assert result["features_truncated"] is True
    assert result["counts"]["features"] == 3


def test_tampered_blob_is_reported(tmp_path: Path) -> None:
    result = inspect_fmk(build_fmk(tmp_path / "part.fmk", tamper=True))
    assert result["integrity"]["ok"] is False
    assert result["integrity"]["mismatches"] == ["blobs/0.brep"]


def test_missing_member_is_reported(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "part.fmk", ghost_member=True)
    result = inspect_fmk(path)
    assert result["integrity"]["missing"] == ["blobs/ghost.brep"]
    assert result["integrity"]["ok"] is False


def test_missing_integrity_is_not_ok(tmp_path: Path) -> None:
    result = inspect_fmk(build_fmk(tmp_path / "part.fmk", include_integrity=False))
    assert result["integrity"]["ok"] is False
    assert result["integrity"]["algorithm"] is None


def test_missing_manifest_is_invalid(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "part.fmk", include_manifest=False)
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_non_zip_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "not.fmk"
    path.write_text("hello", encoding="utf-8")
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_missing_file_is_invalid(tmp_path: Path) -> None:
    with pytest.raises(FmkError):
        inspect_fmk(tmp_path / "absent.fmk")


def test_invalid_manifest_json_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "bad.fmk"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", "{not json")
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_missing_manifest_keys_never_crash(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "sparse.fmk", manifest={"document": {}})
    result = inspect_fmk(path)
    assert result["ok"] is True
    assert result["fileFormatVersion"] is None
    assert result["schemaVersion"] is None
    assert result["documentId"] is None
    assert result["savedWith"] is None
    assert result["counts"]["features"] == 0
    assert result["features"] == []
    assert result["bodies"] == []
    assert result["parameters"] == []


def test_path_is_absolute_in_result(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "relative.fmk")
    result = inspect_fmk(path)
    assert result["path"] == str(path.resolve())


# --------------------------------------------------- hostile / damaged archives


def test_manifest_that_is_not_an_object_is_invalid(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "array.fmk", manifest=[1, 2, 3])
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"
    assert "manifest" in excinfo.value.message


def test_integrity_that_is_not_an_object_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "integrity-array.fmk"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(document()))
        archive.writestr("integrity.json", "[]")
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_integrity_files_that_is_not_an_object_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "integrity-files.fmk"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(document()))
        archive.writestr("integrity.json", json.dumps({"algorithm": "SHA-256", "files": []}))
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_corrupt_member_data_raises_fmk_error(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "corrupt.fmk")
    payload = path.read_bytes()
    corrupted = payload.replace(b"CASCADE Topology V3", b"CASCADE Topology VX")
    assert corrupted != payload
    path.write_bytes(corrupted)

    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_truncated_archive_raises_fmk_error(tmp_path: Path) -> None:
    path = build_fmk(tmp_path / "truncated.fmk")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])

    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


def test_oversized_manifest_is_rejected_by_actual_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = build_fmk(tmp_path / "big-manifest.fmk")
    # The declared size passes the 256 MiB header check; the actual bounded read
    # must still refuse it.
    monkeypatch.setattr(fmk_module, "MAX_JSON_BYTES", 64)
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"
    assert "larger than" in excinfo.value.message


def test_declared_total_size_budget_is_enforced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = build_fmk(tmp_path / "budget.fmk")
    monkeypatch.setattr(fmk_module, "MAX_TOTAL_BYTES", 16)
    with pytest.raises(FmkError) as excinfo:
        inspect_fmk(path)
    assert excinfo.value.code == "invalid_fmk"


class _StubArchive:
    def __init__(self, payload: bytes = b"", error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error

    def open(self, name: str):
        if self.error is not None:
            raise self.error
        return io.BytesIO(self.payload)


def test_bounded_read_caps_actual_bytes_not_headers() -> None:
    archive = _StubArchive(b"x" * 100)
    with pytest.raises(FmkError) as excinfo:
        fmk_module._read_member(archive, "manifest.json", 10, fmk_module._Budget(1000))
    assert excinfo.value.code == "invalid_fmk"


def test_budget_rejects_total_overflow() -> None:
    budget = fmk_module._Budget(5)
    budget.consume(5, "a")
    with pytest.raises(FmkError):
        budget.consume(1, "b")


def test_read_error_becomes_fmk_error() -> None:
    with pytest.raises(FmkError) as excinfo:
        fmk_module._read_member(
            _StubArchive(error=zipfile.BadZipFile("bad")),
            "manifest.json",
            10,
            fmk_module._Budget(),
        )
    assert excinfo.value.code == "invalid_fmk"


def test_hashing_error_becomes_fmk_error() -> None:
    with pytest.raises(FmkError) as excinfo:
        fmk_module._sha256_member(
            _StubArchive(error=OSError("unreadable")), "blobs/0.brep", fmk_module._Budget()
        )
    assert excinfo.value.code == "invalid_fmk"


def test_blob_read_error_becomes_fmk_error() -> None:
    class Info:
        filename = "blobs/0.brep"

        @staticmethod
        def is_dir() -> bool:
            return False

    with pytest.raises(FmkError) as excinfo:
        fmk_module._blobs(
            _StubArchive(error=zipfile.BadZipFile("bad")),
            [Info()],
            fmk_module._Budget(),
        )
    assert excinfo.value.code == "invalid_fmk"


def test_real_foremka_0435_layout(tmp_path: Path) -> None:
    manifest = {
        "fileFormatVersion": 1,
        "document": {
            "schemaVersion": 1,
            "state": {
                "documentId": "doc-real-1",
                "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
                "features": [
                    {"id": "feat-1", "label": "Sweep1", "params": {"kind": "sweep", "angle": 10}}
                ],
                "bodies": [
                    {"id": "body-1", "label": "Bryła1", "featureId": "feat-1", "visible": True}
                ],
                "parameters": [],
                "materials": [],
                "sketches": [],
                "components": [],
            },
        },
    }
    path = build_fmk(tmp_path / "real.fmk", manifest=manifest)

    result = inspect_fmk(path)

    assert result["documentId"] == "doc-real-1"
    assert result["savedWith"]["version"] == "0.4.35"
    assert result["features"][0]["kind"] == "sweep"
    assert result["counts"]["features"] == 1
