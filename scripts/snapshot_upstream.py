#!/usr/bin/env python3
"""Refresh the runtime cache of Foremka's live MCP catalogue.

By default this writes ``catalog-<version>.json`` to the platform cache directory
(mode 0600) and never touches the repository: the project does not bundle vendor
tool descriptions (see PLAN_V2 §0 D1).

Usage:
    uv run python scripts/snapshot_upstream.py
    uv run python scripts/snapshot_upstream.py --out ./tmp-snapshots   # explicit, local only

Foremka must be running; the script never starts it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from foremka_cad_mcp import catalog_cache
from foremka_cad_mcp.config import Settings
from foremka_cad_mcp.upstream import UpstreamClient, UpstreamError, result_json


def log(message: str) -> None:
    print(f"snapshot_upstream: {message}", file=sys.stderr)


async def snapshot(out_dir: Path | None) -> None:
    settings = Settings.from_env()
    client = UpstreamClient(settings)
    try:
        initialize = await client.initialize()
        tools = await client.list_tools()
        status = result_json(await client.call_tool("status", {}))
    finally:
        await client.aclose()

    version = None
    if isinstance(status.get("version"), dict):
        version = status["version"].get("build")
    if not version:
        version = (initialize.get("serverInfo") or {}).get("version") or "unknown"
    version = str(version)

    payload = {
        "version": version,
        "tools": tools,
        "instructions": initialize.get("instructions"),
    }

    if out_dir is None:
        path = catalog_cache.save_cached(settings, version, payload)
        log(f"wrote the runtime cache {path} ({len(tools)} tools, mode 0600)")
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    initialize_doc = {
        "protocolVersion": initialize.get("protocolVersion"),
        "capabilities": initialize.get("capabilities"),
        "serverInfo": initialize.get("serverInfo"),
        "instructions": initialize.get("instructions"),
    }
    initialize_path = out_dir / f"foremka-{version}-initialize.json"
    tools_path = out_dir / f"foremka-{version}-tools.json"
    initialize_path.write_text(json.dumps(initialize_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tools_path.write_text(json.dumps({"tools": tools}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(
        f"wrote {initialize_path} and {tools_path}; do not commit vendor text without the author's permission"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="explicit local directory for a JSON dump (never committed by default)",
    )
    args = parser.parse_args()
    try:
        asyncio.run(snapshot(args.out))
    except UpstreamError as exc:
        log(f"FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
