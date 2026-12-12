"""Feature-level diff of two ``.fmk`` files and a Git textconv representation.

Everything here is offline and stdlib-only; it powers ``foremka_diff_fmk`` and the
``foremka-cad-mcp fmk diff|textconv`` CLI.  With a ``.gitattributes`` entry git can
show a readable diff of binary ``.fmk`` files.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from .fmk import FmkError, _Budget, _sha256_member, inspect_fmk, load_manifest

MAX_PARAM_CHANGES = 200


def _state(manifest: dict) -> dict:
    document = manifest.get("document")
    if not isinstance(document, dict):
        return {}
    state = document.get("state")
    return state if isinstance(state, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _by_id(items: list, key: str = "id") -> dict[str, dict]:
    result: dict[str, dict] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        identifier = item.get(key) or item.get("name")
        if identifier is None:
            continue
        result[str(identifier)] = item
    return result


def _flatten(value: Any, prefix: str, out: list[tuple[str, Any]], limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(value, dict):
        for key in sorted(value):
            if key in ("id",):
                continue
            _flatten(value[key], f"{prefix}.{key}" if prefix else str(key), out, limit)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _flatten(item, f"{prefix}[{index}]", out, limit)
    else:
        out.append((prefix, value))


def _changes(old: Any, new: Any, *, limit: int = MAX_PARAM_CHANGES) -> tuple[list[dict], bool]:
    if old == new:
        # Identical structures can never be truncated: comparing them would only hit
        # the flatten limit and produce a false "truncated" change on large features.
        return ([], False)
    before: list[tuple[str, Any]] = []
    after: list[tuple[str, Any]] = []
    _flatten(old, "", before, limit)
    _flatten(new, "", after, limit)
    before_map = dict(before)
    after_map = dict(after)
    changes: list[dict] = []
    for path in sorted(set(before_map) | set(after_map)):
        a = before_map.get(path)
        b = after_map.get(path)
        if a != b:
            changes.append({"path": path, "a": a, "b": b})
    truncated = len(set(before_map) | set(after_map)) >= limit
    return changes, truncated


def _feature_kind(item: dict) -> Any:
    """Real 0.4.35 manifests keep the kind in ``params.kind``; keep top-level support."""
    params = item.get("params")
    return (
        item.get("kind")
        or (params.get("kind") if isinstance(params, dict) else None)
        or item.get("type")
    )


def _feature_view(item: dict) -> dict:
    return {"id": item.get("id"), "label": item.get("label"), "kind": _feature_kind(item)}


def diff_fmk(a: str | Path, b: str | Path, *, include_blobs: bool = False) -> dict:
    """Compare two ``.fmk`` files; match features, bodies and parameters by id/name."""
    manifest_a = load_manifest(a)
    manifest_b = load_manifest(b)
    state_a = _state(manifest_a)
    state_b = _state(manifest_b)

    features_a = _by_id(_list(state_a.get("features")))
    features_b = _by_id(_list(state_b.get("features")))
    bodies_a = _by_id(_list(state_a.get("bodies")))
    bodies_b = _by_id(_list(state_b.get("bodies")))
    params_a = _by_id(_list(state_a.get("parameters")), key="name")
    params_b = _by_id(_list(state_b.get("parameters")), key="name")

    feature_changes = []
    for identifier in sorted(set(features_a) & set(features_b)):
        changes, truncated = _changes(features_a[identifier], features_b[identifier])
        if changes or truncated:
            item = _feature_view(features_b[identifier])
            item["changes"] = changes
            if truncated:
                item["truncated"] = True
            feature_changes.append(item)

    body_changes = []
    for identifier in sorted(set(bodies_a) & set(bodies_b)):
        changes, truncated = _changes(bodies_a[identifier], bodies_b[identifier])
        if changes or truncated:
            item = {
                "id": identifier,
                "label": bodies_b[identifier].get("label"),
                "changes": changes,
            }
            if truncated:
                item["truncated"] = True
            body_changes.append(item)

    param_changes = []
    for name in sorted(set(params_a) & set(params_b)):
        changes, truncated = _changes(params_a[name], params_b[name])
        if changes or truncated:
            item = {"name": name, "changes": changes}
            if truncated:
                item["truncated"] = True
            param_changes.append(item)

    materials_a = _list(state_a.get("materials"))
    materials_b = _list(state_b.get("materials"))
    sketches_a = len(_list(state_a.get("sketches")))
    sketches_b = len(_list(state_b.get("sketches")))

    result: dict = {
        "a": str(Path(a).resolve()),
        "b": str(Path(b).resolve()),
        "summary": {
            "features_added": len(set(features_b) - set(features_a)),
            "features_removed": len(set(features_a) - set(features_b)),
            "features_changed": len(feature_changes),
            "bodies_added": len(set(bodies_b) - set(bodies_a)),
            "bodies_removed": len(set(bodies_a) - set(bodies_b)),
            "bodies_changed": len(body_changes),
            "parameters_added": len(set(params_b) - set(params_a)),
            "parameters_removed": len(set(params_a) - set(params_b)),
            "parameters_changed": len(param_changes),
            "materials_changed": materials_a != materials_b,
            "sketches_delta": sketches_b - sketches_a,
        },
        "features": {
            "added": [_feature_view(features_b[key]) for key in sorted(set(features_b) - set(features_a))],
            "removed": [_feature_view(features_a[key]) for key in sorted(set(features_a) - set(features_b))],
            "changed": feature_changes,
        },
        "bodies": {
            "added": [
                {"id": key, "label": bodies_b[key].get("label")}
                for key in sorted(set(bodies_b) - set(bodies_a))
            ],
            "removed": [
                {"id": key, "label": bodies_a[key].get("label")}
                for key in sorted(set(bodies_a) - set(bodies_b))
            ],
            "changed": body_changes,
        },
        "parameters": {
            "added": [params_b[key] for key in sorted(set(params_b) - set(params_a))],
            "removed": [params_a[key] for key in sorted(set(params_a) - set(params_b))],
            "changed": param_changes,
        },
        "savedWith": {
            "a": _saved_with(manifest_a),
            "b": _saved_with(manifest_b),
        },
    }
    if include_blobs:
        blobs_a = _blob_hashes(a)
        blobs_b = _blob_hashes(b)
        result["blobs"] = {
            "added": sorted(set(blobs_b) - set(blobs_a)),
            "removed": sorted(set(blobs_a) - set(blobs_b)),
            "changed": sorted(
                name for name in set(blobs_a) & set(blobs_b) if blobs_a[name] != blobs_b[name]
            ),
        }
    return result


def _saved_with(manifest: dict) -> Any:
    document = manifest.get("document")
    if isinstance(document, dict):
        saved = document.get("savedWith")
        if saved:
            return saved
        state = document.get("state")
        if isinstance(state, dict):
            saved = state.get("savedWith")
            if saved:
                return saved
    return manifest.get("savedWith")


def _blob_hashes(path: str | Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    try:
        with zipfile.ZipFile(path) as archive:
            budget = _Budget()
            for info in archive.infolist():
                if not info.filename.startswith("blobs/") or info.is_dir():
                    continue
                try:
                    hashes[info.filename] = _sha256_member(archive, info.filename, budget)
                except FmkError:
                    hashes[info.filename] = ""
    except (OSError, zipfile.BadZipFile):
        return {}
    return hashes


def _value(value: Any) -> str:
    if value is None:
        return "∅"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def render_diff(diff: dict) -> str:
    """Deterministic, sorted, at most one line per change."""
    summary = diff.get("summary", {})
    lines = [
        "foremka .fmk diff",
        f"a: {diff.get('a')}",
        f"b: {diff.get('b')}",
        (
            "summary: "
            f"features +{summary.get('features_added', 0)} -{summary.get('features_removed', 0)} "
            f"~{summary.get('features_changed', 0)}, "
            f"bodies +{summary.get('bodies_added', 0)} -{summary.get('bodies_removed', 0)} "
            f"~{summary.get('bodies_changed', 0)}, "
            f"parameters +{summary.get('parameters_added', 0)} -{summary.get('parameters_removed', 0)} "
            f"~{summary.get('parameters_changed', 0)}"
        ),
    ]
    features = diff.get("features", {})
    lines.append("features:")
    for item in sorted(features.get("added", []), key=lambda entry: str(entry.get("id"))):
        lines.append(f"  + {item.get('id')} {item.get('kind')} {item.get('label')!r}")
    for item in sorted(features.get("removed", []), key=lambda entry: str(entry.get("id"))):
        lines.append(f"  - {item.get('id')} {item.get('kind')} {item.get('label')!r}")
    for item in sorted(features.get("changed", []), key=lambda entry: str(entry.get("id"))):
        lines.append(f"  ~ {item.get('id')} {item.get('kind')} {item.get('label')!r}")
        for change in sorted(item.get("changes", []), key=lambda entry: entry.get("path", "")):
            lines.append(
                f"    {change.get('path')}: {_value(change.get('a'))} -> {_value(change.get('b'))}"
            )
    lines.append("bodies:")
    for section, marker in (("added", "+"), ("removed", "-"), ("changed", "~")):
        for item in sorted(diff.get("bodies", {}).get(section, []), key=lambda entry: str(entry.get("id"))):
            if section == "changed":
                lines.append(f"  ~ {item.get('id')} {item.get('label')!r}")
                for change in sorted(item.get("changes", []), key=lambda entry: entry.get("path", "")):
                    lines.append(
                        f"    {change.get('path')}: {_value(change.get('a'))} -> {_value(change.get('b'))}"
                    )
            else:
                lines.append(f"  {marker} {item.get('id')} {item.get('label')!r}")
    lines.append("parameters:")
    for section, marker in (("added", "+"), ("removed", "-"), ("changed", "~")):
        for item in sorted(diff.get("parameters", {}).get(section, []), key=lambda entry: str(entry.get("name", entry.get("id")))):
            if section == "changed":
                lines.append(f"  ~ {item.get('name')}")
                for change in sorted(item.get("changes", []), key=lambda entry: entry.get("path", "")):
                    lines.append(
                        f"    {change.get('path')}: {_value(change.get('a'))} -> {_value(change.get('b'))}"
                    )
            else:
                lines.append(f"  {marker} {item.get('name')} = {item.get('expression')}")
    blobs = diff.get("blobs")
    if isinstance(blobs, dict):
        lines.append("blobs:")
        for name in sorted(blobs.get("added", [])):
            lines.append(f"  + {name}")
        for name in sorted(blobs.get("removed", [])):
            lines.append(f"  - {name}")
        for name in sorted(blobs.get("changed", [])):
            lines.append(f"  ~ {name}")
    return "\n".join(lines) + "\n"


def render_text(path: str | Path) -> str:
    """Canonical single-file text form used by ``git diff --textconv``."""
    manifest = load_manifest(path)
    summary = inspect_fmk(path)
    state = _state(manifest)
    lines = [
        f"foremka-fmk format={summary.get('fileFormatVersion')} schema={summary.get('schemaVersion')}",
        f"document: {summary.get('documentId')}",
        f"savedWith: {_value(summary.get('savedWith'))}",
        "features:",
    ]
    for item in sorted(_by_id(_list(state.get("features"))).items()):
        feature = item[1]
        lines.append(
            f"  {item[0]} kind={_feature_kind(feature)} label={feature.get('label')!r} "
            f"suppressed={bool(feature.get('suppressed', False))} body={feature.get('resultBodyId')}"
        )
    lines.append("bodies:")
    for item in sorted(_by_id(_list(state.get("bodies"))).items()):
        body = item[1]
        lines.append(
            f"  {item[0]} label={body.get('label')!r} visible={bool(body.get('visible', True))} "
            f"feature={body.get('featureId')} consumedBy={body.get('consumedByFeatureId')}"
        )
    lines.append("parameters:")
    for name, parameter in sorted(_by_id(_list(state.get("parameters")), key="name").items()):
        lines.append(f"  {name} = {parameter.get('expression')}")
    lines.append("sketches: " + str(len(_list(state.get("sketches")))))
    lines.append("materials: " + _value(_list(state.get("materials"))))
    lines.append("blobs:")
    for blob in sorted(summary.get("blobs", []), key=lambda entry: entry.get("name", "")):
        lines.append(f"  {blob.get('name')} bytes={blob.get('bytes')} kind={blob.get('kind')}")
    return "\n".join(lines) + "\n"
