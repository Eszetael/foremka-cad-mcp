"""The eight v2 local tools: checkpoints, diff, mesh, packs, variants, checks.

Every tool returns ``structuredContent`` validated by its ``outputSchema`` plus
the same JSON as one ``TextContent``.  Success criteria and errors follow v1.
"""

from __future__ import annotations

import asyncio
import json
import math
import shutil
from pathlib import Path
from typing import Any

from mcp import types

from . import __version__, notify
from .checkpoints import CheckpointError, slugify
from .checks import PRINTERS, evaluate_design, interference_args
from .elicit import confirm
from .fmk import FmkError
from .fmk_diff import diff_fmk
from .fmk_mesh import MeshError, extract_mesh
from .local_tools import (
    LOCAL_TOOL_DEFS,
    OUTPUT_SCHEMA,
    AppContext,
    InvalidArguments,
    ToolError,
    _as_bool,
    _as_int,
    _as_str,
    _ensure_running,
    _handle_open_file,
    _reject_unknown,
    ok,
    payload_of,
    register_handlers,
)
from .pack import EXPORT_FORMATS, MAX_VARIANTS, create_checkpoint, export_variants, release_pack
from .redact import redact_value


def _annotations(**kwargs: Any) -> types.ToolAnnotations:
    return types.ToolAnnotations(**kwargs)


LOCAL_TOOL_DEFS_V2: list[types.Tool] = [
    types.Tool(
        name="foremka_checkpoint",
        title="Create a checkpoint",
        description=(
            "Save a timestamped .fmk copy of the open project (about 10 ms, no dialog, does not "
            "change the document or its save target), record its SHA-256 and prune the oldest "
            "checkpoints beyond FOREMKA_CHECKPOINT_KEEP."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "label": {
                    "type": "string",
                    "maxLength": 60,
                    "description": "Optional label, slugified into the file name",
                },
                "tab": {"type": "string", "description": "Editor tab from status"},
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_checkpoints",
        title="List checkpoints",
        description="List the local checkpoint store, newest first (offline).",
        inputSchema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20}
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_restore",
        title="Restore a checkpoint",
        description=(
            "Open a checkpoint in Foremka. Copies it to restored/ first (the document is then "
            "bound to that copy), takes a safety checkpoint of the current state, and asks the "
            "user before discarding unsaved changes."
        ),
        inputSchema={
            "type": "object",
            "required": ["checkpoint"],
            "properties": {
                "checkpoint": {"type": "string", "description": "Checkpoint id or absolute path"},
                "discard": {
                    "type": "boolean",
                    "default": False,
                    "description": "Discard unsaved changes without asking (v1 fallback)",
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_diff_fmk",
        title="Diff two .fmk files",
        description=(
            "Offline feature-level diff of two .fmk files: features, bodies, parameters, "
            "materials and optionally blob hashes, matched by id."
        ),
        inputSchema={
            "type": "object",
            "required": ["a", "b"],
            "properties": {
                "a": {"type": "string", "description": "Absolute path of the first .fmk"},
                "b": {"type": "string", "description": "Absolute path of the second .fmk"},
                "include_blobs": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_fmk_extract_mesh",
        title="Extract a mesh from .fmk (experimental)",
        description=(
            "Offline: turn the glTF mesh cache embedded in a .fmk into a binary STL or copy the "
            "GLB. Converts Foremka's Y-up frame to Z-up for STL. Returns mesh_cache_missing when "
            "the cache is absent or stale."
        ),
        inputSchema={
            "type": "object",
            "required": ["path", "out"],
            "properties": {
                "path": {"type": "string", "description": "Absolute path of the .fmk"},
                "out": {"type": "string", "description": "Absolute .stl or .glb output path"},
                "body": {"type": "string", "description": "Body id or label (required with >1 mesh)"},
                "overwrite": {"type": "boolean", "default": False},
                "keep_y_up": {
                    "type": "boolean",
                    "default": False,
                    "description": "Do not convert the mesh to Z-up",
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_release_pack",
        title="Create a release pack",
        description=(
            "One call produces a publishable folder: STEP/3MF/STL exports, an optional .fmk copy, "
            "views.png, a Polish raport.md and a manifest.json with SHA-256 of every file."
        ),
        inputSchema={
            "type": "object",
            "required": ["out_dir", "name"],
            "properties": {
                "out_dir": {"type": "string", "description": "Absolute output directory"},
                "name": {"type": "string", "maxLength": 60, "description": "File name slug"},
                "formats": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(EXPORT_FORMATS)},
                    "default": ["step", "3mf", "stl"],
                },
                "include_fmk": {"type": "boolean", "default": True},
                "include_views": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_export_variants",
        title="Export a variant family",
        description=(
            "Checkpoint the project, read the original parameters from the .fmk, then for each "
            "variant (list or cartesian matrix) set parameters, check history, measure and export. "
            "The original parameter expressions are always restored in a finally block."
        ),
        inputSchema={
            "type": "object",
            "required": ["out_dir"],
            "properties": {
                "variants": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "List of {param: expression} objects",
                },
                "matrix": {
                    "type": "object",
                    "description": "Cartesian product: {param: [values]}",
                },
                "out_dir": {"type": "string", "description": "Absolute output directory"},
                "formats": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(EXPORT_FORMATS)},
                    "default": ["step", "3mf"],
                },
                "include_views": {"type": "boolean", "default": False},
                "stop_on_error": {"type": "boolean", "default": False},
                "max_variants": {"type": "integer", "minimum": 1, "maximum": MAX_VARIANTS, "default": 25},
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "Write into a non-empty out_dir (asks first when false)",
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_check_design",
        title="Check a design for 3D printing",
        description=(
            "Deterministic checks from measure and history: body count, size limits, Y-up-aware "
            "build-volume fit (rotated footprint), volume/mass ranges, interference, failed "
            "operations and a filament estimate. No heuristics that need the kernel."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "rules": {
                    "type": "object",
                    "description": "All keys optional",
                    "properties": {
                        "bodies": {"type": "integer", "minimum": 0},
                        "max_size_mm": {
                            "type": "array",
                            "items": {"type": "number"},
                            "minItems": 3,
                            "maxItems": 3,
                            "description": "Maximum size in Foremka axis order [X, Y (height), Z], in mm",
                        },
                        "min_size_mm": {
                            "type": "array",
                            "items": {"type": "number"},
                            "minItems": 3,
                            "maxItems": 3,
                            "description": "Minimum size in Foremka axis order [X, Y (height), Z], in mm",
                        },
                        "printer": {"type": "string", "enum": sorted(PRINTERS)},
                        "build_volume_mm": {
                            "type": "object",
                            "properties": {
                                "x": {"type": "number"},
                                "y": {"type": "number"},
                                "z": {"type": "number"},
                            },
                        },
                        "volume_mm3": {
                            "type": "object",
                            "properties": {
                                "min": {"type": "number"},
                                "max": {"type": "number"},
                            },
                        },
                        "mass_g": {
                            "type": "object",
                            "properties": {
                                "min": {"type": "number"},
                                "max": {"type": "number"},
                            },
                        },
                        "no_interference": {"type": "boolean"},
                        "no_failed_operations": {"type": "boolean"},
                        "material_density_g_cm3": {"type": "number", "minimum": 0},
                        "filament_diameter_mm": {"type": "number", "minimum": 0},
                    },
                    "additionalProperties": False,
                },
                "include_views": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
    ),
]


def _require_absolute(path_value: Any, name: str) -> Path:
    if not isinstance(path_value, str) or not path_value.strip():
        raise InvalidArguments(f"{name} is required")
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        raise InvalidArguments(f"{name} must be an absolute path")
    return path


def _as_string_list(value: Any, name: str, allowed: tuple[str, ...], default: list[str]) -> list[str]:
    if value is None:
        return list(default)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise InvalidArguments(f"{name} must be a list of strings")
    unknown = [item for item in value if item not in allowed]
    if unknown:
        raise InvalidArguments(f"unsupported {name}: {', '.join(unknown)}")
    return list(value)


async def _handle_checkpoint(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"label", "tab"})
    label = _as_str(arguments, "label")
    if label is not None and len(label) > 60:
        raise InvalidArguments("label must be at most 60 characters")
    tab = _as_str(arguments, "tab")
    record = await create_checkpoint(ctx, label, tab=tab)
    return ok({"ok": True, **record})


async def _handle_checkpoints(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"limit"})
    limit = _as_int(arguments, "limit", 20, 1, 200)
    if ctx.checkpoints is None:  # pragma: no cover - server always configures it
        raise ToolError("checkpoint_not_found", "checkpoint store is not configured")
    return ok({"ok": True, "checkpoints": ctx.checkpoints.list(limit)})


async def _handle_restore(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"checkpoint", "discard"})
    reference = _as_str(arguments, "checkpoint")
    if not reference:
        raise InvalidArguments("checkpoint is required")
    discard = _as_bool(arguments, "discard", False)
    if ctx.checkpoints is None:  # pragma: no cover
        raise ToolError("checkpoint_not_found", "checkpoint store is not configured")
    try:
        source = ctx.checkpoints.resolve(reference)
    except CheckpointError as exc:
        raise ToolError(exc.code, exc.message) from exc
    record = ctx.checkpoints.record(source)
    status, _launched = await _ensure_running(ctx)
    if status.get("unsavedChanges") and not discard:
        answer = await confirm(
            ctx,
            f"Przywrócić punkt kontrolny „{record['label']}”? Niezapisane zmiany zostaną utracone.",
        )
        if answer is False:
            raise ToolError("declined_by_user", "the user declined to discard unsaved changes")
        if answer is None:
            raise ToolError(
                "unsaved_changes",
                "Foremka has unsaved changes; save them first or pass discard=true after the user agreed.",
                hint="save_project first, or pass discard=true after the user agreed",
            )
        discard = True

    safety = None
    try:
        safety = await create_checkpoint(ctx, "przed-przywroceniem")
    except (ToolError, FmkError) as exc:  # a failed safety copy must not block the restore
        await notify.log(f"nie udało się utworzyć checkpointu bezpieczeństwa: {exc}", "warning")
    copy = ctx.checkpoints.restored_path(record["id"])
    try:
        shutil.copy2(source, copy)
        ctx.checkpoints.secure(copy)
    except OSError as exc:
        raise ToolError("checkpoint_not_found", f"cannot copy {source.name}: {exc}") from exc
    opened = await _handle_open_file(ctx, {"path": str(copy), "discard": True})
    payload = payload_of(opened)
    if opened.isError or payload.get("ok") is False:
        raise ToolError(
            str(payload.get("error") or "open_failed"),
            str(payload.get("message") or "Foremka did not open the restored copy"),
        )
    await notify.log(f"przywrócono checkpoint {record['id']} jako {copy.name}")
    return ok(
        {
            "ok": True,
            "restored_from": str(source.resolve()),
            "opened_path": str(copy.resolve()),
            "project": payload.get("project"),
            "bodies": payload.get("bodies") or [],
            "safety_checkpoint": safety,
        }
    )


def _require_fmk(path: Path) -> Path:
    if not path.is_file():
        raise ToolError("file_not_found", f"no such file: {path}")
    if path.suffix.lower() != ".fmk":
        raise ToolError("unsupported_file_type", "the file is not a .fmk archive")
    return path


async def _handle_diff_fmk(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"a", "b", "include_blobs"})
    a = _require_fmk(_require_absolute(arguments.get("a"), "a"))
    b = _require_fmk(_require_absolute(arguments.get("b"), "b"))
    include_blobs = _as_bool(arguments, "include_blobs", False)
    try:
        diff = await asyncio.to_thread(diff_fmk, a, b, include_blobs=include_blobs)
    except FmkError as exc:
        raise ToolError(exc.code, exc.message) from exc
    return ok({"ok": True, **diff})


async def _handle_extract_mesh(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"path", "out", "body", "overwrite", "keep_y_up"})
    source = _require_fmk(_require_absolute(arguments.get("path"), "path"))
    out = _require_absolute(arguments.get("out"), "out")
    if out.suffix.lower() not in (".stl", ".glb"):
        raise InvalidArguments("out must end with .stl or .glb")
    body = _as_str(arguments, "body")
    overwrite = _as_bool(arguments, "overwrite", False)
    keep_y_up = _as_bool(arguments, "keep_y_up", False)
    if out.exists() and not overwrite:
        raise InvalidArguments(f"{out} already exists; pass overwrite=true")
    try:
        result = await asyncio.to_thread(
            extract_mesh, source, out, body=body, keep_y_up=keep_y_up
        )
    except MeshError as exc:
        raise ToolError(exc.code, exc.message) from exc
    return ok(result)


async def _handle_release_pack(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(
        arguments,
        {"out_dir", "name", "formats", "include_fmk", "include_views", "overwrite"},
    )
    out_dir = _require_absolute(arguments.get("out_dir"), "out_dir")
    name = _as_str(arguments, "name")
    if not name:
        raise InvalidArguments("name is required")
    if len(name) > 60:
        raise InvalidArguments("name must be at most 60 characters")
    formats = _as_string_list(arguments.get("formats"), "formats", EXPORT_FORMATS, ["step", "3mf", "stl"])
    include_fmk = _as_bool(arguments, "include_fmk", True)
    include_views = _as_bool(arguments, "include_views", True)
    overwrite = _as_bool(arguments, "overwrite", False)
    await _ensure_running(ctx)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        answer = await confirm(
            ctx, f"Katalog „{out_dir}” nie jest pusty. Zapisać pliki i nadpisać istniejące?"
        )
        if answer is False:
            raise ToolError("declined_by_user", "the user declined to overwrite the directory")
        if answer is None:
            raise InvalidArguments(
                f"{out_dir} is not empty; pass overwrite=true after the user agreed"
            )
        overwrite = True
    result = await release_pack(
        ctx,
        out_dir=out_dir,
        name=name,
        formats=formats,
        include_fmk=include_fmk,
        include_views=include_views,
    )
    return ok(result)


async def _handle_export_variants(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(
        arguments,
        {
            "variants",
            "matrix",
            "out_dir",
            "formats",
            "include_views",
            "stop_on_error",
            "max_variants",
            "overwrite",
        },
    )
    variants = arguments.get("variants")
    matrix = arguments.get("matrix")
    if variants is not None and matrix is not None:
        raise InvalidArguments("provide variants or matrix, not both")
    if variants is None and matrix is None:
        raise InvalidArguments("provide variants or matrix")
    out_dir = _require_absolute(arguments.get("out_dir"), "out_dir")
    formats = _as_string_list(arguments.get("formats"), "formats", EXPORT_FORMATS, ["step", "3mf"])
    include_views = _as_bool(arguments, "include_views", False)
    stop_on_error = _as_bool(arguments, "stop_on_error", False)
    max_variants = _as_int(arguments, "max_variants", 25, 1, MAX_VARIANTS)
    overwrite = _as_bool(arguments, "overwrite", False)
    await _ensure_running(ctx)
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        answer = await confirm(
            ctx, f"Katalog „{out_dir}” nie jest pusty. Zapisać warianty i nadpisać istniejące?"
        )
        if answer is False:
            raise ToolError("declined_by_user", "the user declined to overwrite the directory")
        if answer is None:
            raise InvalidArguments(
                f"{out_dir} is not empty; pass overwrite=true after the user agreed"
            )
    result = await export_variants(
        ctx,
        variants=variants,
        matrix=matrix,
        out_dir=out_dir,
        formats=formats,
        include_views=include_views,
        stop_on_error=stop_on_error,
        max_variants=max_variants,
    )
    return ok(result)


_RULE_KEYS = {
    "bodies",
    "max_size_mm",
    "min_size_mm",
    "printer",
    "build_volume_mm",
    "volume_mm3",
    "mass_g",
    "no_interference",
    "no_failed_operations",
    "material_density_g_cm3",
    "filament_diameter_mm",
}


async def _handle_check_design(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"rules", "include_views"})
    rules = arguments.get("rules", {})
    if not isinstance(rules, dict):
        raise InvalidArguments("rules must be an object")
    unknown = sorted(set(rules) - _RULE_KEYS)
    if unknown:
        raise InvalidArguments(f"unknown rule(s): {', '.join(unknown)}")
    printer = rules.get("printer")
    if printer is not None and printer not in PRINTERS:
        raise InvalidArguments(f"unknown printer preset {printer!r}")
    for key in ("max_size_mm", "min_size_mm"):
        value = rules.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or len(value) != 3:
            raise InvalidArguments(f"{key} must be a list of three numbers")
        for item in value:
            if (
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(item)
                or item <= 0
            ):
                raise InvalidArguments(
                    f"{key} must contain three positive finite numbers"
                )
    include_views = _as_bool(arguments, "include_views", False)

    await _ensure_running(ctx)
    from .upstream import result_json

    measured = result_json(await ctx.upstream.call_tool("measure", {}))
    history = result_json(await ctx.upstream.call_tool("history", {"action": "list"}))
    interference = None
    if rules.get("no_interference") is True:
        names = interference_args(measured)
        if len(names) >= 2:
            interference = result_json(
                await ctx.upstream.call_tool("measure", {"interference": names})
            )
    evaluation = evaluate_design(rules, measured, history, interference)
    payload = {"ok": True, **evaluation}
    redacted = redact_value(payload)
    content: list[types.ContentBlock] = [
        types.TextContent(type="text", text=json.dumps(redacted, ensure_ascii=False))
    ]
    if include_views:
        views = await ctx.upstream.call_tool("views", {})
        for item in views.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "image":
                content.append(
                    types.ImageContent(
                        type="image",
                        data=str(item.get("data", "")),
                        mimeType=str(item.get("mimeType", "image/png")),
                    )
                )
    return types.CallToolResult(
        content=content,
        structuredContent=redacted,
        isError=False,
    )


LOCAL_HANDLERS_V2 = {
    "foremka_checkpoint": _handle_checkpoint,
    "foremka_checkpoints": _handle_checkpoints,
    "foremka_restore": _handle_restore,
    "foremka_diff_fmk": _handle_diff_fmk,
    "foremka_fmk_extract_mesh": _handle_extract_mesh,
    "foremka_release_pack": _handle_release_pack,
    "foremka_export_variants": _handle_export_variants,
    "foremka_check_design": _handle_check_design,
}

ALL_LOCAL_TOOL_DEFS = LOCAL_TOOL_DEFS + LOCAL_TOOL_DEFS_V2
register_handlers(LOCAL_HANDLERS_V2)

__all__ = [
    "ALL_LOCAL_TOOL_DEFS",
    "LOCAL_HANDLERS_V2",
    "LOCAL_TOOL_DEFS_V2",
    "slugify",
    "version_note",
]

version_note = f"foremka-cad-mcp {__version__}"
