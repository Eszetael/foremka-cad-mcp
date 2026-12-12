"""Offline mesh extraction from the glTF cache embedded in ``.fmk`` archives.

Foremka stores a mesh cache per body as a glTF binary blob.  This module turns it
into a binary STL (GitHub previews STL natively) or copies the GLB.  The cache
can be absent or stale, so the tool returns ``mesh_cache_missing`` instead of
inventing geometry.  Experimental.
"""

from __future__ import annotations

import json
import math
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any

from .fmk import MAX_MEMBER_BYTES, FmkError, _dict, _list, load_manifest

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
COMPONENT = {
    5120: ("b", 1),
    5121: ("B", 1),
    5122: ("h", 2),
    5123: ("H", 2),
    5125: ("I", 4),
    5126: ("f", 4),
}
TYPE_SIZE = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
MAX_TRIANGLES = 2_000_000
MAX_ACCESSOR_ELEMENTS = 20_000_000
MESH_ERRORS = (
    TypeError,
    ValueError,
    KeyError,
    IndexError,
    struct.error,
    UnicodeDecodeError,
)


class MeshError(FmkError):
    pass


def _int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MeshError("mesh_cache_missing", f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise MeshError("mesh_cache_missing", f"{name} must be >= {minimum}")
    return value


def _require_list(value: Any, name: str) -> list:
    if not isinstance(value, list):
        raise MeshError("mesh_cache_missing", f"{name} must be a list")
    return value


def _body_refs(manifest: dict) -> dict[str, int]:
    """Map body id/label to blob number from ``state.bodyMeshes``."""
    document = _dict(manifest.get("document"))
    state = _dict(document.get("state"))
    meshes = state.get("bodyMeshes")
    refs: dict[str, int] = {}
    if isinstance(meshes, dict):
        for key, value in meshes.items():
            number = _blob_number(value)
            if number is not None:
                refs[str(key)] = number
    elif isinstance(meshes, list):
        for index, value in enumerate(meshes):
            number = _blob_number(value)
            if number is not None:
                refs[str(index)] = number
    return refs


def _blob_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        for key in ("__blob__", "blob", "index", "glb"):
            inner = value.get(key)
            if isinstance(inner, bool):
                continue
            if isinstance(inner, int):
                return inner
            if isinstance(inner, dict):
                nested = _blob_number(inner)
                if nested is not None:
                    return nested
    return None


def _match_body(manifest: dict, body: str) -> str | None:
    document = _dict(manifest.get("document"))
    state = _dict(document.get("state"))
    for item in _list(state.get("bodies")):
        if not isinstance(item, dict):
            continue
        if body in (item.get("id"), item.get("label")):
            return str(item.get("id") or item.get("label"))
    return None


def _find_blob(archive: zipfile.ZipFile, number: int) -> str | None:
    exact = f"blobs/{number}"
    if exact in archive.namelist():
        return exact
    prefix = f"blobs/{number}."
    for name in archive.namelist():
        if name.startswith(prefix):
            return name
    return None


def _read_blob(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = archive.getinfo(name)
        if info.file_size > MAX_MEMBER_BYTES:
            raise MeshError("mesh_cache_missing", f"{name} is larger than 256 MiB")
        with archive.open(name) as handle:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_MEMBER_BYTES:
                    raise MeshError("mesh_cache_missing", f"{name} expands beyond 256 MiB")
                chunks.append(chunk)
            return b"".join(chunks)
    except MeshError:
        raise
    except (
        KeyError,
        OSError,
        RuntimeError,
        ValueError,
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
    ) as exc:
        raise MeshError("mesh_cache_missing", f"cannot read {name}: {exc}") from exc


def parse_glb(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 12:
        raise MeshError("mesh_cache_missing", "the mesh blob is not a GLB file")
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC or version != 2:
        raise MeshError("mesh_cache_missing", "the mesh blob is not a glTF 2 binary")
    offset = 12
    gltf: dict | None = None
    binary = b""
    end = min(length, len(data))
    while offset + 8 <= end:
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        if offset + chunk_length > end:
            raise MeshError("mesh_cache_missing", "GLB chunk runs past the file")
        chunk = data[offset : offset + chunk_length]
        offset += chunk_length
        if chunk_type == CHUNK_JSON:
            try:
                decoded = json.loads(chunk.decode("utf-8").rstrip("\x00 "))
            except (UnicodeDecodeError, ValueError) as exc:
                raise MeshError("mesh_cache_missing", f"invalid glTF JSON: {exc}") from exc
            if not isinstance(decoded, dict):
                raise MeshError("mesh_cache_missing", "the glTF JSON chunk must be an object")
            gltf = decoded
        elif chunk_type == CHUNK_BIN:
            binary = chunk
    if gltf is None:
        raise MeshError("mesh_cache_missing", "the GLB has no JSON chunk")
    return gltf, binary


def _accessor(gltf: dict, binary: bytes, index: int) -> tuple[list[Any], int]:
    accessors = _require_list(gltf.get("accessors"), "accessors")
    views = _require_list(gltf.get("bufferViews"), "bufferViews")
    if not 0 <= index < len(accessors):
        raise MeshError("mesh_cache_missing", f"missing accessor {index}")
    accessor = _dict(accessors[index])
    count = _int(accessor.get("count", 0), "accessor count", minimum=0)
    if count > MAX_ACCESSOR_ELEMENTS:
        raise MeshError("mesh_cache_missing", "accessor has too many elements")
    component = _int(accessor.get("componentType", 0), "componentType")
    type_name = accessor.get("type", "SCALAR")
    if not isinstance(type_name, str):
        raise MeshError("mesh_cache_missing", "accessor type must be a string")
    if component not in COMPONENT:
        raise MeshError("mesh_cache_missing", f"unsupported componentType {component}")
    fmt_char, component_size = COMPONENT[component]
    width = TYPE_SIZE.get(type_name)
    if width is None:
        raise MeshError("mesh_cache_missing", f"unsupported accessor type {type_name}")
    view_index = accessor.get("bufferView")
    if view_index is None:
        raise MeshError("mesh_cache_missing", "sparse accessors are not supported")
    view_index = _int(view_index, "bufferView", minimum=0)
    if view_index >= len(views):
        raise MeshError("mesh_cache_missing", "bufferView index is out of range")
    view = _dict(views[view_index])
    view_offset = _int(view.get("byteOffset", 0), "byteOffset", minimum=0)
    stride_value = view.get("byteStride")
    stride = (
        component_size * width
        if stride_value is None
        else _int(stride_value, "byteStride", minimum=0) or component_size * width
    )
    accessor_offset = _int(accessor.get("byteOffset", 0), "accessor byteOffset", minimum=0)
    base = view_offset + accessor_offset
    element_size = component_size * width
    if count and base + (count - 1) * stride + element_size > len(binary):
        raise MeshError("mesh_cache_missing", "accessor points past the BIN chunk")
    values: list[Any] = []
    for position in range(count):
        start = base + position * stride
        item = struct.unpack_from("<" + fmt_char * width, binary, start)
        values.append(item if width > 1 else item[0])
    return values, component


def glb_triangles(data: bytes) -> list[tuple[tuple[float, float, float], ...]]:
    gltf, binary = parse_glb(data)
    triangles: list[tuple[tuple[float, float, float], ...]] = []
    try:
        for mesh in _require_list(gltf.get("meshes"), "meshes"):
            for primitive in _require_list(_dict(mesh).get("primitives"), "primitives"):
                primitive = _dict(primitive)
                if _int(primitive.get("mode", 4), "mode") != 4:
                    raise MeshError(
                        "mesh_cache_missing", "only triangle primitives (mode 4) are supported"
                    )
                attributes = primitive.get("attributes")
                if not isinstance(attributes, dict):
                    raise MeshError("mesh_cache_missing", "primitive attributes must be an object")
                position_index = attributes.get("POSITION")
                if position_index is None:
                    continue
                position_index = _int(position_index, "POSITION index", minimum=0)
                positions, _ = _accessor(gltf, binary, position_index)
                indices_value = primitive.get("indices")
                if indices_value is None:
                    indices = list(range(len(positions)))
                else:
                    indices, _ = _accessor(
                        gltf, binary, _int(indices_value, "indices index", minimum=0)
                    )
                for start in range(0, len(indices) - 2, 3):
                    if len(triangles) >= MAX_TRIANGLES:
                        raise MeshError(
                            "mesh_cache_missing",
                            f"mesh exceeds {MAX_TRIANGLES} triangles",
                        )
                    points = tuple(
                        (
                            float(positions[int(indices[start + k])][0]),
                            float(positions[int(indices[start + k])][1]),
                            float(positions[int(indices[start + k])][2]),
                        )
                        for k in range(3)
                    )
                    triangles.append(points)  # type: ignore[arg-type]
    except MeshError:
        raise
    except MESH_ERRORS as exc:
        raise MeshError("mesh_cache_missing", f"invalid GLB mesh: {exc}") from exc
    return triangles


def to_z_up(
    points: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    """Foremka is Y-up; STL consumers expect Z-up: (x, y, z) -> (x, -z, y)."""
    return tuple((x, -z, y) for x, y, z in points)  # type: ignore[misc]


def _normal(points: tuple[tuple[float, float, float], ...]) -> tuple[float, float, float]:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = points
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length == 0:
        return (0.0, 0.0, 0.0)
    return (nx / length, ny / length, nz / length)


def write_stl(path: Path, triangles: list[tuple[tuple[float, float, float], ...]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        header = b"foremka-cad-mcp offline mesh (experimental)"
        handle.write(header.ljust(80, b"\x00")[:80])
        handle.write(struct.pack("<I", len(triangles)))
        for points in triangles:
            normal = _normal(points)
            handle.write(struct.pack("<3f", *normal))
            for point in points:
                handle.write(struct.pack("<3f", *point))
            handle.write(struct.pack("<H", 0))
    return len(triangles)


def extract_mesh(
    fmk_path: str | Path,
    out_path: str | Path,
    *,
    body: str | None = None,
    keep_y_up: bool = False,
) -> dict:
    source = Path(fmk_path)
    destination = Path(out_path)
    suffix = destination.suffix.lower()
    if suffix not in (".stl", ".glb"):
        raise MeshError("unsupported_file_type", "out must end with .stl or .glb")
    manifest = load_manifest(source)
    refs = _body_refs(manifest)
    if not refs:
        raise MeshError(
            "mesh_cache_missing",
            "this .fmk has no bodyMeshes glTF cache; re-save it in Foremka 0.4.35+",
        )
    if body is not None:
        key = _match_body(manifest, body) or body
        if key not in refs:
            raise MeshError("mesh_cache_missing", f"no mesh cache for body {body!r}")
        number = refs[key]
        selected = key
    elif len(refs) == 1:
        selected, number = next(iter(refs.items()))
    else:
        raise MeshError(
            "invalid_arguments",
            f"body is required ({len(refs)} meshes): {', '.join(sorted(refs))}",
        )
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError) as exc:
        raise MeshError(
            "invalid_fmk", f"{source.name} is not a readable .fmk archive: {exc}"
        ) from exc
    with archive:
        blob_name = _find_blob(archive, number)
        if blob_name is None:
            raise MeshError("mesh_cache_missing", f"blob {number} for body {selected!r} is missing")
        data = _read_blob(archive, blob_name)
    if suffix == ".glb":
        if data[:4] != b"glTF":
            raise MeshError("mesh_cache_missing", f"{blob_name} is not a GLB mesh")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return {
            "ok": True,
            "out": str(destination.resolve()),
            "bytes": len(data),
            "triangles": 0,
            "body": selected,
            "source_blob": blob_name,
            "experimental": True,
        }
    triangles = glb_triangles(data)
    if not keep_y_up:
        triangles = [to_z_up(points) for points in triangles]
    count = write_stl(destination, triangles)
    return {
        "ok": True,
        "out": str(destination.resolve()),
        "bytes": destination.stat().st_size,
        "triangles": count,
        "body": selected,
        "source_blob": blob_name,
        "experimental": True,
    }