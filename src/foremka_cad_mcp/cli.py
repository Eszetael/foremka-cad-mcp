"""Command line entry point.

With no arguments the binary is the stdio MCP server (Orca/other clients are
unchanged).  Subcommands are offline ``.fmk`` utilities:

    foremka-cad-mcp                          # stdio MCP server
    foremka-cad-mcp fmk info <path>
    foremka-cad-mcp fmk textconv <path>      # git diff --textconv helper
    foremka-cad-mcp fmk diff <a> <b> [--blobs]
    foremka-cad-mcp fmk mesh <path> <out> [--body NAME] [--keep-y-up]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .fmk import FmkError, inspect_fmk
from .fmk_diff import diff_fmk, render_diff, render_text
from .fmk_mesh import MeshError, extract_mesh


def _fmk_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="foremka-cad-mcp fmk", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    info = sub.add_parser("info", help="print a JSON summary of a .fmk file")
    info.add_argument("path")

    textconv = sub.add_parser("textconv", help="canonical text form for git diff")
    textconv.add_argument("path")

    diff = sub.add_parser("diff", help="feature-level diff of two .fmk files")
    diff.add_argument("a")
    diff.add_argument("b")
    diff.add_argument("--blobs", action="store_true", help="also compare blob hashes")

    mesh = sub.add_parser("mesh", help="extract STL/GLB from the .fmk mesh cache")
    mesh.add_argument("path")
    mesh.add_argument("out")
    mesh.add_argument("--body")
    mesh.add_argument("--keep-y-up", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        from .server import main as server_main

        server_main()
        return 0
    if args[0] in ("-h", "--help"):
        print(__doc__, file=sys.stderr)
        return 0
    if args[0] == "--version":
        print(__version__)
        return 0
    if args[0] != "fmk":
        print(f"foremka-cad-mcp: unknown command {args[0]!r}; try --help", file=sys.stderr)
        return 2
    parser = _fmk_parser()
    try:
        namespace = parser.parse_args(args[1:])
    except SystemExit as exc:  # argparse already printed the message
        return int(exc.code or 2)
    try:
        if namespace.command == "info":
            print(
                json.dumps(
                    inspect_fmk(Path(namespace.path)), ensure_ascii=False, indent=2
                )
            )
        elif namespace.command == "textconv":
            sys.stdout.write(render_text(Path(namespace.path)))
        elif namespace.command == "diff":
            diff = diff_fmk(Path(namespace.a), Path(namespace.b), include_blobs=namespace.blobs)
            sys.stdout.write(render_diff(diff))
        elif namespace.command == "mesh":
            result = extract_mesh(
                Path(namespace.path),
                Path(namespace.out),
                body=namespace.body,
                keep_y_up=namespace.keep_y_up,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (FmkError, MeshError) as exc:
        print(f"foremka-cad-mcp: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"foremka-cad-mcp: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
