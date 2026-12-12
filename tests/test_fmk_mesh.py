from __future__ import annotations

import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest

import foremka_cad_mcp.fmk_mesh as mesh_module
from foremka_cad_mcp.fmk_mesh import (
    MeshError,
    _read_blob,
    extract_mesh,
    glb_triangles,
    parse_glb,
)

POSITIONS = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def make_glb(
    positions: list[tuple[float, float, float]] = POSITIONS,
    indices: list[int] | None = None,
    mode: int = 4,
) -> bytes:
    indices = [0, 1, 2] if indices is None else indices
    position_bytes = b"".join(struct.pack("<3f", *point) for point in positions)
    index_bytes = b"".join(struct.pack("<H", index) for index in indices)
    binary = position_bytes + index_bytes
    padding = (-len(binary)) % 4
    binary += b"\x00" * padding
    gltf = {
        "asset": {"version": "2.0", "generator": "foremka-cad-mcp tests"},
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(position_bytes)},
            {"buffer": 0, "byteOffset": len(position_bytes), "byteLength": len(index_bytes)},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(positions),
                "type": "VEC3",
            },
            {"bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0},
                        "indices": 1,
                        "mode": mode,
                    }
                ]
            }
        ],
    }
    raw_json = json.dumps(gltf).encode("utf-8")
    raw_json += b" " * ((-len(raw_json)) % 4)
    chunks = struct.pack("<II", len(raw_json), 0x4E4F534A) + raw_json
    chunks += struct.pack("<II", len(binary), 0x004E4942) + binary
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


def make_fmk(path: Path, *, body_meshes: dict | None, glb: bytes | None = None, extra_blobs: dict[str, bytes] | None = None) -> Path:
    state = {
        "features": [],
        "bodies": [{"id": "body-1", "label": "Bryła1"}],
        "sketches": [],
        "parameters": [],
        "materials": [],
        "components": [],
    }
    if body_meshes is not None:
        state["bodyMeshes"] = body_meshes
    manifest = {
        "fileFormatVersion": 1,
        "document": {
            "schemaVersion": 1,
            "id": "00000000-0000-4000-8000-000000000000",
            "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
            "state": state,
        },
    }
    members = {"manifest.json": json.dumps(manifest).encode("utf-8")}
    if glb is not None:
        members["blobs/0.glb"] = glb
    members.update(extra_blobs or {})
    files = {name: hashlib.sha256(data).hexdigest() for name, data in members.items()}
    members["integrity.json"] = json.dumps({"algorithm": "SHA-256", "files": files}).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def build_glb(gltf: object, binary: bytes) -> bytes:
    raw_json = json.dumps(gltf).encode("utf-8")
    raw_json += b" " * ((-len(raw_json)) % 4)
    chunks = struct.pack("<II", len(raw_json), 0x4E4F534A) + raw_json
    chunks += struct.pack("<II", len(binary), 0x004E4942) + binary
    return struct.pack("<III", 0x46546C67, 2, 12 + len(chunks)) + chunks


def simple_gltf(**overrides) -> dict:
    binary = b"".join(struct.pack("<3f", *point) for point in POSITIONS)
    indices = b"".join(struct.pack("<H", index) for index in (0, 1, 2))
    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(binary) + len(indices)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(binary)},
            {"buffer": 0, "byteOffset": len(binary), "byteLength": len(indices)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
    }
    gltf.update(overrides)
    return gltf


def simple_binary(indices: tuple[int, ...] = (0, 1, 2), extra_points: tuple = ()) -> bytes:
    points = list(POSITIONS) + list(extra_points)
    binary = b"".join(struct.pack("<3f", *point) for point in points)
    binary += b"".join(struct.pack("<H", index) for index in indices)
    return binary


def read_stl(path: Path) -> list[list[tuple[float, float, float]]]:
    raw = path.read_bytes()
    count = struct.unpack_from("<I", raw, 80)[0]
    triangles = []
    offset = 84
    for _ in range(count):
        values = struct.unpack_from("<12fH", raw, offset)
        offset += 50
        triangles.append(
            [
                (values[3], values[4], values[5]),
                (values[6], values[7], values[8]),
                (values[9], values[10], values[11]),
            ]
        )
    return triangles


def test_extract_stl_and_convert_to_z_up(tmp_path: Path) -> None:
    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": {"__blob__": 0}}}, glb=make_glb())
    out = tmp_path / "part.stl"

    result = extract_mesh(source, out)

    assert result["ok"] is True
    assert result["triangles"] == 1
    assert result["body"] == "body-1"
    assert result["source_blob"] == "blobs/0.glb"
    assert result["experimental"] is True
    assert out.stat().st_size == 84 + 50
    triangles = read_stl(out)
    # Y-up (0,1,0) becomes Z-up (0,0,1).
    assert triangles[0] == [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]


def test_keep_y_up_skips_the_transform(tmp_path: Path) -> None:
    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": 0}}, glb=make_glb())
    out = tmp_path / "part.stl"
    extract_mesh(source, out, keep_y_up=True)
    assert read_stl(out)[0][2] == (0.0, 1.0, 0.0)


def test_copy_glb(tmp_path: Path) -> None:
    data = make_glb()
    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": {"__blob__": 0}}}, glb=data)
    out = tmp_path / "part.glb"
    result = extract_mesh(source, out)
    assert out.read_bytes() == data
    assert result["triangles"] == 0


def test_missing_cache(tmp_path: Path) -> None:
    source = make_fmk(tmp_path / "part.fmk", body_meshes=None, glb=make_glb())
    with pytest.raises(MeshError) as excinfo:
        extract_mesh(source, tmp_path / "part.stl")
    assert excinfo.value.code == "mesh_cache_missing"


def test_missing_blob(tmp_path: Path) -> None:
    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": {"__blob__": 7}}})
    with pytest.raises(MeshError) as excinfo:
        extract_mesh(source, tmp_path / "part.stl")
    assert excinfo.value.code == "mesh_cache_missing"


def test_body_selection_required_with_multiple_meshes(tmp_path: Path) -> None:
    source = make_fmk(
        tmp_path / "part.fmk",
        body_meshes={
            "body-1": {"glb": {"__blob__": 0}},
            "body-2": {"glb": {"__blob__": 1}},
        },
        glb=make_glb(),
        extra_blobs={"blobs/1.glb": make_glb()},
    )
    with pytest.raises(MeshError) as excinfo:
        extract_mesh(source, tmp_path / "part.stl")
    assert excinfo.value.code == "invalid_arguments"
    result = extract_mesh(source, tmp_path / "part.stl", body="Bryła1")
    assert result["body"] == "body-1"


def test_non_triangle_mode_is_rejected(tmp_path: Path) -> None:
    source = make_fmk(
        tmp_path / "part.fmk",
        body_meshes={"body-1": {"glb": {"__blob__": 0}}},
        glb=make_glb(mode=1),
    )
    with pytest.raises(MeshError) as excinfo:
        extract_mesh(source, tmp_path / "part.stl")
    assert excinfo.value.code == "mesh_cache_missing"


def test_invalid_output_extension(tmp_path: Path) -> None:
    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": {"__blob__": 0}}}, glb=make_glb())
    with pytest.raises(MeshError):
        extract_mesh(source, tmp_path / "part.obj")


def test_unindexed_primitive(tmp_path: Path) -> None:
    # Rewrite the GLB without an indices accessor.
    gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 36}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
    }
    binary = b"".join(struct.pack("<3f", *point) for point in POSITIONS)
    data = build_glb(gltf, binary)

    source = make_fmk(tmp_path / "part.fmk", body_meshes={"body-1": {"glb": {"__blob__": 0}}}, glb=data)
    result = extract_mesh(source, tmp_path / "part.stl")
    assert result["triangles"] == 1


# --------------------------------------------------------- malformed GLB input


def test_parse_glb_rejects_a_non_object_json_chunk() -> None:
    with pytest.raises(MeshError) as excinfo:
        parse_glb(build_glb([], b""))
    assert excinfo.value.code == "mesh_cache_missing"
    assert "object" in excinfo.value.message


def test_parse_glb_rejects_a_chunk_past_the_file() -> None:
    data = bytearray(build_glb(simple_gltf(), simple_binary()))
    struct.pack_into("<I", data, 12, 10**6)  # JSON chunk length larger than the file
    with pytest.raises(MeshError):
        parse_glb(bytes(data))


def test_out_of_range_buffer_view() -> None:
    gltf = simple_gltf()
    gltf["accessors"][0]["bufferView"] = 5
    with pytest.raises(MeshError):
        glb_triangles(build_glb(gltf, simple_binary()))


def test_negative_byte_offset() -> None:
    gltf = simple_gltf()
    gltf["bufferViews"][0]["byteOffset"] = -1
    with pytest.raises(MeshError):
        glb_triangles(build_glb(gltf, simple_binary()))


@pytest.mark.parametrize(
    "field,value",
    [
        ("count", "3"),
        ("count", True),
        ("componentType", "5126"),
        ("bufferView", True),
    ],
)
def test_non_integer_accessor_fields(field: str, value: object) -> None:
    gltf = simple_gltf()
    gltf["accessors"][0][field] = value
    with pytest.raises(MeshError):
        glb_triangles(build_glb(gltf, simple_binary()))


def test_non_integer_mode() -> None:
    gltf = simple_gltf()
    gltf["meshes"][0]["primitives"][0]["mode"] = "4"
    with pytest.raises(MeshError):
        glb_triangles(build_glb(gltf, simple_binary()))


def test_meshes_and_accessors_must_be_lists() -> None:
    with pytest.raises(MeshError):
        glb_triangles(build_glb(simple_gltf(meshes={}), simple_binary()))
    gltf = simple_gltf()
    gltf["accessors"] = {}
    with pytest.raises(MeshError):
        glb_triangles(build_glb(gltf, simple_binary()))


def test_zero_stride_falls_back_to_the_element_size() -> None:
    gltf = simple_gltf()
    gltf["bufferViews"][0]["byteStride"] = 0
    assert len(glb_triangles(build_glb(gltf, simple_binary()))) == 1


def test_triangle_cap_is_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mesh_module, "MAX_TRIANGLES", 1)
    gltf = simple_gltf()
    gltf["accessors"][0]["count"] = 4
    gltf["bufferViews"][0]["byteLength"] = 48
    gltf["accessors"][1]["count"] = 6
    gltf["bufferViews"][1]["byteOffset"] = 48
    gltf["bufferViews"][1]["byteLength"] = 12
    gltf["buffers"][0]["byteLength"] = 60
    binary = simple_binary(indices=(0, 1, 2, 0, 2, 3), extra_points=((1.0, 1.0, 0.0),))
    with pytest.raises(MeshError) as excinfo:
        glb_triangles(build_glb(gltf, binary))
    assert "triangles" in excinfo.value.message


def test_accessor_count_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mesh_module, "MAX_ACCESSOR_ELEMENTS", 1)
    with pytest.raises(MeshError):
        glb_triangles(build_glb(simple_gltf(), simple_binary()))


class _BrokenArchive:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def getinfo(self, name: str):
        return type("Info", (), {"file_size": 1})()

    def open(self, name: str):
        raise self.error


def test_read_blob_wraps_zlib_errors() -> None:
    import zlib

    with pytest.raises(MeshError) as excinfo:
        _read_blob(_BrokenArchive(zlib.error("bad")), "blobs/0.glb")
    assert excinfo.value.code == "mesh_cache_missing"


def test_read_blob_wraps_eof_errors() -> None:
    with pytest.raises(MeshError):
        _read_blob(_BrokenArchive(EOFError("truncated")), "blobs/0.glb")
