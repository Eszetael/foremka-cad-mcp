"""Release packs and parameter-variant families.

Both workflows are built only on tools that already exist upstream:
``status``, ``measure``, ``history``, ``set_parameter``, ``save_project`` and
``views``.  Variants always restore the original parameter expressions in a
``finally`` block, even when a variant fails.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import itertools
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, notify
from .checkpoints import slugify
from .checks import failed_operations
from .fmk import FmkError, load_manifest
from .local_tools import AppContext, ToolError
from .redact import redact
from .upstream import result_json

logger = logging.getLogger(__name__)

EXPORT_FORMATS = ("step", "stp", "iges", "igs", "brep", "stl", "3mf", "obj", "ply")
MAX_VARIANTS = 100
DEFAULT_MAX_VARIANTS = 25

REPORT_NAME = "raport.md"
MANIFEST_NAME = "manifest.json"
BOM_NAME = "bom.csv"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _payload(result: dict) -> dict:
    return result_json(result)


def _require_ok(result: dict, action: str) -> dict:
    payload = _payload(result)
    if result.get("isError") or payload.get("ok") is False:
        message = payload.get("error") or payload.get("message") or f"{action} failed"
        raise ToolError("foremka_error", redact(str(message)))
    return payload


async def create_checkpoint(
    ctx: AppContext, label: str | None, *, tab: str | None = None
) -> dict:
    store = ctx.checkpoints
    if store is None:  # pragma: no cover - server always sets it
        raise ToolError("checkpoint_failed", "checkpoint store is not configured")
    path = store.path_for(label)
    arguments: dict[str, Any] = {"path": str(path)}
    if tab is not None:
        arguments["tab"] = tab
    result = await ctx.upstream.call_tool("save_project", arguments)
    payload = _payload(result)
    if result.get("isError") or payload.get("ok") is False:
        message = payload.get("error") or payload.get("message") or "save_project failed"
        raise ToolError("checkpoint_failed", redact(str(message)))
    if not path.is_file():
        raise ToolError(
            "checkpoint_failed", f"Foremka reported success but {path.name} was not written"
        )
    store.secure(path)
    record = store.record(path)
    removed = store.prune()
    await notify.log(
        f"checkpoint {record['id']} ({record['bytes']} B)"
        + (f"; usunięto {len(removed)} starych" if removed else "")
    )
    await notify.resources_changed()
    return record


async def _image_png(ctx: AppContext) -> bytes | None:
    result = await ctx.upstream.call_tool("views", {})
    payload = _payload(result)
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "image" and isinstance(item.get("data"), str):
                return base64.b64decode(item["data"])
    if payload.get("ok") is False:
        return None
    return None


def _body_row(body: dict) -> dict:
    size = body.get("size") if isinstance(body.get("size"), list) else []
    return {
        "name": body.get("name"),
        "size": size,
        "volume": body.get("volume"),
        "area": body.get("area"),
        "mass": body.get("mass"),
    }


def _parameter_rows(parameters: Any) -> list[dict]:
    rows: list[dict] = []
    if not isinstance(parameters, list):
        return rows
    for parameter in parameters:
        if not isinstance(parameter, dict):
            continue
        name = parameter.get("name") or parameter.get("id")
        if name is None:
            continue
        expression = parameter.get("expression")
        value = parameter.get("value")
        rows.append(
            {
                "name": str(name),
                "expression": str(expression) if expression is not None else "—",
                "value": value,
            }
        )
    return rows


def _parameter_rows_from_fmk(path: Path) -> list[dict]:
    """Read the project parameter table from a saved .fmk file."""
    try:
        manifest = load_manifest(path)
    except FmkError:
        return []
    document = manifest.get("document")
    state = document.get("state") if isinstance(document, dict) else None
    parameters = state.get("parameters") if isinstance(state, dict) else None
    return _parameter_rows(parameters)


def _parameter_rows_from_script(script: Any) -> list[dict]:
    """Best-effort fallback for models without a saved .fmk: parse ``param()`` calls."""
    if not isinstance(script, str):
        return []
    rows: list[dict] = []
    for match in re.finditer(
        r"(\w+)\s*=\s*param\(\s*[\"']([^\"']+)[\"']\s*(?:,\s*([^)]*))?\)", script
    ):
        name = match.group(2) or match.group(1)
        expression = (match.group(3) or "").strip() or "—"
        rows.append({"name": name, "expression": expression, "value": None})
    return rows


def _report_pl(
    *,
    name: str,
    status: dict,
    bodies: list[dict],
    operations: list[dict],
    parameters: Any,
    files: list[dict],
) -> str:
    version = (status.get("version") or {}).get("build") if isinstance(status.get("version"), dict) else None
    lines = [
        f"# Paczka wydawnicza: {name}",
        "",
        f"- Projekt: {status.get('project') or '(projekt niezapisany)'}",
        f"- Foremka: {version or 'nieznana'}",
        f"- Wygenerowano: {_utc_now()} (foremka-cad-mcp {__version__})",
        "",
        "## Bryły",
        "",
        "| Bryła | Wymiary [mm] | Objętość [mm³] | Pole [mm²] | Masa [g] |",
        "|---|---|---|---|---|",
    ]
    for body in bodies:
        size = " × ".join(str(round(float(value), 2)) for value in body.get("size", []))
        lines.append(
            f"| {body.get('name')} | {size} | {body.get('volume')} | {body.get('area')} | "
            f"{body.get('mass') if body.get('mass') is not None else '—'} |"
        )
    lines += ["", "## Operacje", "", "| Nazwa | Rodzaj |", "|---|---|"]
    for operation in operations:
        lines.append(f"| {operation.get('name') or operation.get('id')} | {operation.get('kind')} |")
    lines += ["", "## Parametry", ""]
    if parameters:
        lines += ["| Parametr | Wyrażenie | Wartość |", "|---|---|---|"]
        for parameter in parameters:
            if not isinstance(parameter, dict):
                continue
            lines.append(
                f"| {parameter.get('name')} | {parameter.get('expression')} | "
                f"{parameter.get('value') if parameter.get('value') is not None else '—'} |"
            )
    else:
        lines.append("- brak parametrów (model CadQuery albo projekt bez parametrów)")
    lines += ["", "## Pliki", "", "| Plik | Bajty | SHA-256 |", "|---|---|---|"]
    for item in files:
        lines.append(f"| {item['name']} | {item['bytes']} | {item['sha256']} |")
    lines += [
        "",
        "> Paczka wygenerowana przez niezależny serwer MCP. Foremka CAD jest produktem jej autora.",
        "",
    ]
    return redact("\n".join(lines))


async def release_pack(
    ctx: AppContext,
    *,
    out_dir: Path,
    name: str,
    formats: list[str],
    include_fmk: bool,
    include_views: bool,
) -> dict:
    status = _payload(await ctx.upstream.call_tool("status", {}))
    if status.get("connected") is False:
        raise ToolError("foremka_not_running", "Foremka has no connected editor tab")
    measured = _payload(await ctx.upstream.call_tool("measure", {}))
    history = _payload(await ctx.upstream.call_tool("history", {"action": "list"}))
    bodies = [body for body in measured.get("bodies", []) if isinstance(body, dict)]
    operations = [op for op in history.get("operations", []) if isinstance(op, dict)]
    parameters: list[dict] = _parameter_rows(status.get("parameters"))
    fmk_path: Path | None = None

    out_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(name)
    files: list[dict] = []

    def note(path: Path) -> None:
        files.append({"name": path.name, "bytes": path.stat().st_size, "sha256": _sha256(path)})

    for fmt in formats:
        path = out_dir / f"{slug}.{fmt}"
        _require_ok(
            await ctx.upstream.call_tool(
                "save_project", {"path": str(path), "overwrite": True}
            ),
            f"save_project {fmt}",
        )
        if not path.is_file():
            raise ToolError("foremka_error", f"Foremka did not write {path.name}")
        note(path)

    if include_fmk:
        path = out_dir / f"{slug}.fmk"
        _require_ok(
            await ctx.upstream.call_tool(
                "save_project", {"path": str(path), "overwrite": True}
            ),
            "save_project fmk",
        )
        if not path.is_file():
            raise ToolError("foremka_error", f"Foremka did not write {path.name}")
        note(path)
        fmk_path = path

    if fmk_path is not None:
        parameters = _parameter_rows_from_fmk(fmk_path) or parameters
    if not parameters:
        try:
            model = _payload(await ctx.upstream.call_tool("read_model", {}))
        except Exception:  # noqa: BLE001 - read_model is optional; the report must still be written
            model = {}
        parameters = _parameter_rows_from_script(model.get("script")) or parameters

    if include_views:
        png = await _image_png(ctx)
        if png is None:
            raise ToolError("foremka_error", "Foremka returned no views image")
        image_path = out_dir / "views.png"
        image_path.write_bytes(png)
        note(image_path)

    report = out_dir / REPORT_NAME
    report.write_text(
        _report_pl(
            name=name,
            status=status,
            bodies=bodies,
            operations=operations,
            parameters=parameters,
            files=files,
        ),
        encoding="utf-8",
    )
    note(report)

    manifest = {
        "tool": "foremka-cad-mcp",
        "version": __version__,
        "foremka_version": (
            (status.get("version") or {}).get("build")
            if isinstance(status.get("version"), dict)
            else None
        ),
        "created_at": _utc_now(),
        "project": status.get("project"),
        "files": files,
        "bodies": [_body_row(body) for body in bodies],
        "operations": [
            {"name": op.get("name"), "kind": op.get("kind"), "id": op.get("id")} for op in operations
        ],
    }
    manifest_path = out_dir / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    await notify.log(f"release pack {slug}: {len(files)} plików w {out_dir}")
    return {
        "ok": True,
        "out_dir": str(out_dir.resolve()),
        "files": files,
        "bodies": [_body_row(body) for body in bodies],
        "report": REPORT_NAME,
        "manifest": MANIFEST_NAME,
    }


def _expand_variants(variants: Any, matrix: Any, max_variants: int) -> list[dict[str, str]]:
    if isinstance(variants, list) and variants:
        rows: list[dict[str, str]] = []
        for item in variants:
            if not isinstance(item, dict) or not item:
                raise ToolError("invalid_arguments", "each variant must be a non-empty object")
            rows.append({str(key): str(value) for key, value in item.items()})
    elif isinstance(matrix, dict) and matrix:
        keys = list(matrix)
        columns: list[list[str]] = []
        for key in keys:
            values = matrix[key]
            if not isinstance(values, list) or not values:
                raise ToolError("invalid_arguments", f"matrix[{key!r}] must be a non-empty list")
            columns.append([str(value) for value in values])
        rows = [dict(zip(keys, combination)) for combination in itertools.product(*columns)]
    else:
        raise ToolError("invalid_arguments", "provide variants or matrix")
    if len(rows) > max_variants:
        raise ToolError(
            "too_many_variants",
            f"{len(rows)} variants exceeds max_variants={max_variants}",
        )
    return rows


def _parameters_from_fmk(path: Path) -> dict[str, str]:
    try:
        manifest = load_manifest(path)
    except FmkError as exc:
        raise ToolError("invalid_fmk", exc.message) from exc
    document = manifest.get("document")
    state = document.get("state") if isinstance(document, dict) else None
    parameters = state.get("parameters") if isinstance(state, dict) else None
    result: dict[str, str] = {}
    if isinstance(parameters, list):
        for parameter in parameters:
            if not isinstance(parameter, dict):
                continue
            name = parameter.get("name") or parameter.get("id")
            expression = parameter.get("expression")
            if name is None:
                continue
            if expression is None:
                expression = parameter.get("value")
            result[str(name)] = str(expression) if expression is not None else ""
    return result


def _variant_slug(params: dict[str, str]) -> str:
    parts = [f"{key}-{value}" for key, value in sorted(params.items())]
    return slugify("-".join(parts)) or "wariant"


def _write_bom(path: Path, variants: list[dict], param_names: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(
            ["variant", "param", "size_x", "size_y", "size_z", "volume_mm3", "mass_g", "files"]
        )
        for variant in variants:
            body = (variant.get("bodies") or [{}])[0] if variant.get("bodies") else {}
            size = body.get("size") or [None, None, None]
            params = ";".join(
                f"{name}={variant['params'].get(name, '')}" for name in param_names
            )
            writer.writerow(
                [
                    variant["index"],
                    params,
                    size[0] if len(size) > 0 else None,
                    size[1] if len(size) > 1 else None,
                    size[2] if len(size) > 2 else None,
                    body.get("volume"),
                    body.get("mass"),
                    "|".join(variant.get("files", [])),
                ]
            )


async def export_variants(
    ctx: AppContext,
    *,
    variants: Any,
    matrix: Any,
    out_dir: Path,
    formats: list[str],
    include_views: bool,
    stop_on_error: bool,
    max_variants: int,
) -> dict:
    rows = _expand_variants(variants, matrix, max_variants)
    checkpoint = await create_checkpoint(ctx, "przed-wariantami")
    original = _parameters_from_fmk(Path(checkpoint["path"]))
    if not original:
        raise ToolError(
            "no_parameters",
            "the project has no parameters; variants need a Foremka-language model with param()",
            checkpoint=checkpoint,
        )
    requested = sorted({name for row in rows for name in row})
    unknown = [name for name in requested if name not in original]
    if unknown:
        raise ToolError(
            "no_parameters",
            f"unknown parameter(s): {', '.join(unknown)} (available: {', '.join(sorted(original))})",
            checkpoint=checkpoint,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    restore_errors: list[str] = []
    try:
        for index, params in enumerate(rows, start=1):
            directory = out_dir / f"{index:02d}-{_variant_slug(params)}"
            entry: dict[str, Any] = {
                "index": index,
                "params": params,
                "ok": False,
                "bodies": [],
                "files": [],
            }
            try:
                for name, expression in params.items():
                    _require_ok(
                        await ctx.upstream.call_tool(
                            "set_parameter", {"name": name, "expression": expression}
                        ),
                        f"set_parameter {name}",
                    )
                history = _payload(await ctx.upstream.call_tool("history", {"action": "list"}))
                failed = failed_operations(history)
                if failed:
                    entry["error"] = "variant_failed"
                    entry["failed_operations"] = [
                        operation.get("name") or operation.get("id") for operation in failed
                    ]
                    results.append(entry)
                    if stop_on_error:
                        break
                    continue
                measured = _payload(await ctx.upstream.call_tool("measure", {}))
                entry["bodies"] = [body for body in measured.get("bodies", []) if isinstance(body, dict)]
                directory.mkdir(parents=True, exist_ok=True)
                for fmt in formats:
                    path = directory / f"{_variant_slug(params)}.{fmt}"
                    _require_ok(
                        await ctx.upstream.call_tool(
                            "save_project", {"path": str(path), "overwrite": True}
                        ),
                        f"save_project {fmt}",
                    )
                    if path.is_file():
                        entry["files"].append(str(path.relative_to(out_dir)))
                if include_views:
                    png = await _image_png(ctx)
                    if png:
                        image_path = directory / "views.png"
                        image_path.write_bytes(png)
                        entry["files"].append(str(image_path.relative_to(out_dir)))
                entry["ok"] = True
            except ToolError as exc:
                entry["error"] = exc.code
                entry["message"] = exc.message
                if stop_on_error:
                    results.append(entry)
                    break
            results.append(entry)
    finally:
        for name, expression in original.items():
            try:
                result = await ctx.upstream.call_tool(
                    "set_parameter", {"name": name, "expression": expression}
                )
                payload = result_json(result)
                if result.get("isError") or payload.get("ok") is False:
                    restore_errors.append(name)
            except Exception as exc:  # noqa: BLE001 - restore must never be skipped  # pragma: no cover
                logger.warning("could not restore parameter %s: %s", name, redact(str(exc)))
                restore_errors.append(name)

    restored = not restore_errors
    if restored:
        try:
            status = _payload(await ctx.upstream.call_tool("status", {}))
            current = status.get("parameters")
            if isinstance(current, list):
                current_map = {
                    str(item.get("name") or item.get("id")): str(item.get("expression") or "")
                    for item in current
                    if isinstance(item, dict)
                }
                for name, expression in original.items():
                    if name in current_map and current_map[name] != expression:
                        restore_errors.append(name)
            restored = not restore_errors
        except Exception:  # pragma: no cover - verification is best effort
            logger.debug("could not verify restored parameters", exc_info=True)

    manifest = {
        "tool": "foremka-cad-mcp",
        "version": __version__,
        "created_at": _utc_now(),
        "checkpoint": checkpoint,
        "original_parameters": original,
        "restored": restored,
        "variants": results,
    }
    manifest_path = out_dir / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_bom(out_dir / BOM_NAME, results, sorted(original))
    await notify.log(
        f"warianty: {len(results)} szt., przywrócono parametry={restored} (checkpoint {checkpoint['id']})"
    )

    if not restored:
        raise ToolError(
            "restore_incomplete",
            "could not restore every parameter; the checkpoint has the original values",
            checkpoint=checkpoint,
            variants=results,
            restore_errors=restore_errors,
        )
    return {
        "ok": True,
        "variants": results,
        "restored": True,
        "checkpoint": checkpoint,
        "manifest": MANIFEST_NAME,
        "bom": BOM_NAME,
    }
