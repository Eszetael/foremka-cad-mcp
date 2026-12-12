"""The MCP server: 14 local tools, Foremka's tools, resources and prompts.

``stdout`` carries nothing but MCP JSON-RPC frames; every log line goes to
``stderr`` through :class:`RedactingFormatter`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sys
import time
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

from . import __version__, notify, prompts, resources
from .catalog import Catalog
from .checkpoints import CheckpointStore
from .config import Settings
from .late import LateResultMailbox
from .local_tools import (
    NOT_RUNNING_MESSAGE,
    AppContext,
    dispatch_local,
    error_result,
)
from .normalize import normalize_is_error
from .pack import create_checkpoint
from .process import ForemkaProcess, LaunchError
from .redact import redact, redact_value
from .tools_v2 import ALL_LOCAL_TOOL_DEFS
from .upstream import UpstreamClient, UpstreamError, UpstreamUnavailable, first_text, result_json

logger = logging.getLogger(__name__)

INSTRUCTIONS = """This server controls Foremka CAD 0.4.35+ running on this computer (a GUI program; it must be running
with a project open). Local tools: foremka_connection (diagnose), foremka_launch (start the program and
wait for the editor), foremka_open_file (open a .fmk or import STEP/IGES from disk),
foremka_inspect_fmk (read a .fmk file offline), foremka_shutdown (only for a Foremka this server started),
foremka_camera (fit/standard view/opt-in zoom),
foremka_checkpoint / foremka_checkpoints / foremka_restore (safe snapshots), foremka_diff_fmk (offline
compare), foremka_fmk_extract_mesh (offline STL/GLB, experimental), foremka_release_pack (STEP/3MF/STL/
FMK/views/report in one folder), foremka_export_variants (parameter family with guaranteed restore) and
foremka_check_design (deterministic 3D-print checks). Resources expose project status/model/history/views,
checkpoints, a Polish guide and live references. Polish workflow prompts are available through
prompts/list. Every other tool is Foremka's own and is forwarded unchanged; start with `status`, then
`reference`. Foremka's own guidance, when cached from a live connection, follows.
"""

LATE_POLL_S = 5.0
LATE_PROGRESS_EVERY_S = 5.0


class RedactingFormatter(logging.Formatter):
    """Formatter that scrubs ``fml_…`` tokens from messages and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def _convert_result(result: dict) -> types.CallToolResult:
    content: list[types.ContentBlock] = []
    raw_content = result.get("content")
    if isinstance(raw_content, list):
        for item in raw_content:
            if not isinstance(item, dict):
                content.append(
                    types.TextContent(
                        type="text",
                        text=redact(json.dumps(item, ensure_ascii=False)),
                    )
                )
                continue
            item_type = item.get("type")
            if item_type == "text":
                content.append(
                    types.TextContent(type="text", text=redact(str(item.get("text", ""))))
                )
            elif item_type == "image":
                content.append(
                    types.ImageContent(
                        type="image",
                        data=str(item.get("data", "")),
                        mimeType=str(item.get("mimeType", "image/png")),
                    )
                )
            else:
                content.append(
                    types.TextContent(
                        type="text", text=redact(json.dumps(item, ensure_ascii=False))
                    )
                )
    structured = result.get("structuredContent")
    return types.CallToolResult(
        content=content,
        structuredContent=redact_value(structured) if isinstance(structured, dict) else None,
        isError=normalize_is_error(result),
    )


def _still_running(result: dict) -> tuple[str, dict] | None:
    payload = result_json(result)
    if payload.get("stillRunning") is not True:
        return None
    call = payload.get("call")
    if not isinstance(call, str) or not call:
        return None
    return call, payload


def _delivered_result(entry: Any) -> types.CallToolResult:
    """Build the tool result for a late entry, marking it as delivered late."""
    payload = result_json(entry.result)
    payload["deliveredLate"] = True
    payload["seconds"] = entry.seconds
    redacted = redact_value(payload)
    content: list[types.ContentBlock] = [
        types.TextContent(type="text", text=json.dumps(redacted, ensure_ascii=False))
    ]
    for item in entry.result.get("content") or []:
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
        isError=bool(entry.is_error) or normalize_is_error(entry.result),
    )


def _with_waited(result: types.CallToolResult, waited_s: float) -> types.CallToolResult:
    texts = [
        {"type": "text", "text": item.text}
        for item in result.content
        if isinstance(item, types.TextContent)
    ]
    payload = result_json({"content": texts})
    if not payload:
        return result
    payload["proxyWaitedS"] = round(waited_s, 3)
    redacted = redact_value(payload)
    content: list[types.ContentBlock] = [
        types.TextContent(type="text", text=json.dumps(redacted, ensure_ascii=False))
    ]
    for item in result.content:
        if not isinstance(item, types.TextContent):
            content.append(item)
    return types.CallToolResult(
        content=content,
        structuredContent=redacted,
        isError=result.isError,
    )


def _replace_text(result: dict, payload: dict) -> dict:
    """Return a copy of an upstream result whose first text item is *payload*."""
    text = json.dumps(redact_value(payload), ensure_ascii=False)
    content: list = []
    replaced = False
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text" and not replaced:
            content.append({**item, "text": text})
            replaced = True
        else:
            content.append(item)
    if not replaced:
        content.insert(0, {"type": "text", "text": text})
    annotation = {**result, "content": content, "structuredContent": redact_value(payload)}
    return annotation


def _first_image(result: dict) -> dict | None:
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "image":
            return item
    return None


def _annotate_viewport(ctx: AppContext, result: dict) -> dict:
    """Warn when a camera change produced exactly the previous image (throttled frame)."""
    payload = result_json(result)
    image = _first_image(result)
    camera = payload.get("camera")
    data = image.get("data") if image is not None else None
    if not payload or not isinstance(data, str) or not data:
        return result
    digest = hashlib.sha256(data.encode("ascii", "ignore")).hexdigest()
    previous = ctx.last_viewport
    ctx.last_viewport = {"image": digest, "camera": camera, "at": time.monotonic()}
    if previous is None or previous.get("image") != digest:
        return result
    old_camera = json.dumps(previous.get("camera"), sort_keys=True, ensure_ascii=False)
    new_camera = json.dumps(camera, sort_keys=True, ensure_ascii=False)
    if old_camera == new_camera:
        return result
    payload["staleFrameWarning"] = (
        "the camera metadata changed but the viewport image is byte-identical to the previous "
        "one; Chromium may have throttled the unfocused window. Call viewport again, or launch "
        "Foremka with the default anti-throttling switches (FOREMKA_BACKGROUND_FLAGS=1)."
    )
    payload["staleFrame"] = True
    return _replace_text(result, payload)


MESH_FAILURE_MARKERS = (
    "negative volume element",
    "negative-volume element",
    "ujemna objętość elementu",
    "ujemna objetosc elementu",
    "negative volume",
)


def _annotate_simulation(result: dict) -> dict:
    """Add an actionable hint when Foremka's modal mesher rejects the mesh."""
    payload = result_json(result)
    if not payload:
        return result
    blob = json.dumps(payload, ensure_ascii=False).casefold()
    if not any(marker in blob for marker in MESH_FAILURE_MARKERS):
        return result
    payload["meshPercentHint"] = (
        "Foremka's modal (FEM) mesher reported a negative-volume element. This is an upstream "
        "mesher limitation, not a document error: retry simulation solve with a coarser mesh "
        "(edit_study meshPercent about 5-10) or a finer one (about 1.5-2) and, if it persists, "
        "replace the problematic union (for example a square stem) or use a local mesh control. "
        "The minimal reproduction is recorded in docs/KNOWN_ISSUES.md."
    )
    payload["upstreamIssue"] = "negative-volume-element"
    return _replace_text(result, payload)


def build_server(
    settings: Settings,
    *,
    upstream: UpstreamClient | None = None,
    process: ForemkaProcess | None = None,
    catalog: Catalog | None = None,
    checkpoints: CheckpointStore | None = None,
    mailbox: LateResultMailbox | None = None,
) -> Server:
    catalog = catalog if catalog is not None else Catalog.from_cache(settings)
    upstream = upstream if upstream is not None else UpstreamClient(settings)
    process = process if process is not None else ForemkaProcess(settings)
    store = checkpoints if checkpoints is not None else CheckpointStore(
        settings.checkpoint_dir, settings.checkpoint_keep
    )
    box = mailbox if mailbox is not None else LateResultMailbox()
    ctx = AppContext(
        settings=settings,
        upstream=upstream,
        process=process,
        catalog=catalog,
        mailbox=box,
        checkpoints=store,
    )

    instructions = INSTRUCTIONS
    if catalog.instructions:
        instructions = f"{INSTRUCTIONS}\n{catalog.instructions}"

    server: Server = Server("foremka-cad-mcp", version=__version__, instructions=instructions)
    server.app_context = ctx  # type: ignore[attr-defined]

    catalog_refreshed = False

    async def _absorb(result: dict) -> dict:
        payload = result_json(result)
        if payload:
            box.absorb(payload)
        return result

    async def _foremka_version() -> str:
        try:
            status = await _absorb(await upstream.call_tool("status", {}))
            payload = result_json(status)
        except UpstreamError:
            return "unknown"
        version = payload.get("version")
        if isinstance(version, dict) and isinstance(version.get("build"), str):
            return version["build"]
        return "unknown"

    def _is_destructive(name: str, arguments: dict) -> bool:
        if name == "run_script" and arguments.get("replaces") is True:
            return True
        tool = catalog.get(name)
        annotations = tool.annotations if tool is not None else None
        return bool(annotations is not None and annotations.destructiveHint is True)

    async def _auto_checkpoint(name: str, arguments: dict) -> None:
        if not settings.auto_checkpoint or not _is_destructive(name, arguments):
            return
        now = time.monotonic()
        if (
            ctx.last_auto_checkpoint is not None
            and now - ctx.last_auto_checkpoint < settings.auto_checkpoint_min_s
        ):
            return
        try:
            status = result_json(await _absorb(await upstream.call_tool("status", {})))
            if not status.get("bodies") and not status.get("unsavedChanges"):
                return
            record = await create_checkpoint(ctx, "auto")
            # Start the cooldown only after a checkpoint actually exists.
            ctx.last_auto_checkpoint = now
            await notify.log(f"auto-checkpoint {record['id']} przed {name}")
        except Exception as exc:  # a checkpoint failure must never block the call
            logger.warning("auto-checkpoint failed: %s", redact(str(exc)), exc_info=True)
            await notify.log(f"auto-checkpoint nie powiódł się: {exc}", "warning")

    async def _refresh_catalog(session: Any) -> None:
        nonlocal catalog_refreshed
        if catalog_refreshed:
            return
        try:
            live_tools = await upstream.list_tools()
        except Exception:
            logger.warning("could not refresh the upstream tool catalogue", exc_info=True)
            return
        if not live_tools:
            logger.warning("upstream returned an empty tool list; keeping the catalogue")
            return
        changed = catalog.update_from_live(live_tools, upstream.instructions)
        catalog_refreshed = True
        try:
            version = await _foremka_version()
            catalog.store(settings, version, live_tools)
            await notify.log(f"katalog narzędzi zapisany w pamięci podręcznej (Foremka {version})")
        except Exception:
            logger.warning("could not cache the upstream catalogue", exc_info=True)
        if changed:
            await session.send_tool_list_changed()

    async def _refresh_catalog_now() -> None:
        await _refresh_catalog(server.request_context.session)

    ctx.refresh_catalog = _refresh_catalog_now

    async def _wait_for_late(
        call: str,
        original: types.CallToolResult,
        *,
        progress_token: Any,
        request_ctx: Any,
    ) -> types.CallToolResult:
        started = time.monotonic()
        last_progress = 0.0
        while time.monotonic() - started < settings.wait_long_calls_s:
            entry = box.get(call)
            if entry is not None:
                if entry.lost:
                    return _with_waited(original, time.monotonic() - started)
                return _delivered_result(entry)
            elapsed = time.monotonic() - started
            if progress_token is not None and elapsed - last_progress >= min(LATE_PROGRESS_EVERY_S, 1.0):
                last_progress = elapsed
                try:
                    await request_ctx.session.send_progress_notification(
                        progress_token,
                        elapsed,
                        None,
                        f"Foremka nadal liczy ({elapsed:.0f} s)",
                        related_request_id=str(request_ctx.request_id),
                    )
                except Exception:
                    logger.debug("could not send late-call progress", exc_info=True)
            await asyncio.sleep(min(LATE_POLL_S, max(0.05, settings.wait_long_calls_s / 4)))
            try:
                status = await _absorb(await upstream.call_tool("status", {}))
                busy = result_json(status).get("busy") or result_json(status).get("stillRunning")
                _ = busy
            except UpstreamError:
                continue
            entry = box.get(call)
            if entry is not None:
                if entry.lost:
                    return _with_waited(original, time.monotonic() - started)
                return _delivered_result(entry)
        return _with_waited(original, time.monotonic() - started)

    async def _call_upstream(name: str, arguments: dict) -> types.CallToolResult:
        request_ctx = server.request_context
        meta = request_ctx.meta
        progress_token = getattr(meta, "progressToken", None) if meta is not None else None

        async def forward(params: dict) -> None:
            if progress_token is None:
                return
            await request_ctx.session.send_progress_notification(
                progress_token,
                params.get("progress", 0),
                params.get("total"),
                params.get("message"),
                related_request_id=str(request_ctx.request_id),
            )

        async def attempt() -> dict:
            return await upstream.call_tool(
                name,
                arguments,
                progress_token=progress_token,
                on_progress=forward if progress_token is not None else None,
            )

        await _auto_checkpoint(name, arguments)

        try:
            result = await attempt()
        except UpstreamUnavailable:
            if not settings.autostart or settings.launcher is None:
                return error_result("foremka_not_running", NOT_RUNNING_MESSAGE)
            try:
                await notify.log(f"Foremka nie działa — uruchamiam przed {name}")
                await process.ensure_running(upstream, settings.start_timeout_s)
            except LaunchError as exc:
                return error_result(exc.code, exc.message, **exc.extra)
            except UpstreamError as exc:
                return error_result(exc.code, exc.message)
            try:
                result = await attempt()
            except UpstreamUnavailable:
                return error_result("foremka_not_running", NOT_RUNNING_MESSAGE)
            except UpstreamError as exc:
                return error_result(exc.code, exc.message)
        except UpstreamError as exc:
            return error_result(exc.code, exc.message)

        if name == "status":
            await _absorb(result)
        elif name == "viewport":
            result = _annotate_viewport(ctx, result)
        elif name == "simulation":
            result = _annotate_simulation(result)

        converted = _convert_result(result)

        if name != "status":
            running = _still_running(result)
            if running is not None and settings.wait_long_calls_s > 0:
                call, _payload = running
                try:
                    converted = await _wait_for_late(
                        call,
                        converted,
                        progress_token=progress_token,
                        request_ctx=request_ctx,
                    )
                except asyncio.CancelledError:
                    # Stop waiting only; never cancel the script in Foremka.
                    return converted

        await _refresh_catalog(request_ctx.session)
        return converted

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        return ALL_LOCAL_TOOL_DEFS + catalog.tools

    @server.call_tool(validate_input=False)
    async def _call_tool(name: str, arguments: dict | None) -> types.CallToolResult:
        arguments = arguments or {}
        if name in {tool.name for tool in ALL_LOCAL_TOOL_DEFS}:
            return await dispatch_local(ctx, name, arguments)
        if name in catalog.names:
            return await _call_upstream(name, arguments)
        return error_result("invalid_arguments", f"unknown tool {redact(name)!r}")

    @server.list_resources()
    async def _list_resources() -> list[types.Resource]:
        return resources.list_resources()

    @server.list_resource_templates()
    async def _resource_templates() -> list[types.ResourceTemplate]:
        return resources.list_resource_templates()

    @server.read_resource()
    async def _read_resource(uri: Any) -> Any:
        return await resources.read_resource(str(uri), ctx, store)

    @server.list_prompts()
    async def _list_prompts() -> list[types.Prompt]:
        return prompts.list_prompts()

    @server.get_prompt()
    async def _get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
        return await prompts.get_prompt(name, arguments, ctx)

    @server.completion()
    async def _complete(
        ref: Any, argument: Any, context: Any
    ) -> types.Completion | None:
        return await prompts.complete(ref, argument, ctx)

    @server.set_logging_level()
    async def _set_level(level: types.LoggingLevel) -> None:
        logging.getLogger().setLevel(logging.getLevelNamesMapping().get(level.upper(), logging.WARNING))

    return server


async def _run_stdio(settings: Settings) -> None:
    server = build_server(settings)
    ctx: AppContext = server.app_context  # type: ignore[attr-defined]
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(
                    NotificationOptions(tools_changed=True, resources_changed=True)
                ),
            )
    finally:
        await ctx.upstream.aclose()


def main() -> None:
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"foremka-cad-mcp: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    level = logging.getLevelNamesMapping().get(settings.log_level, logging.WARNING)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(RedactingFormatter("%(levelname)s:%(name)s:%(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    if settings.log_level not in logging.getLevelNamesMapping():
        logging.getLogger(__name__).warning(
            "unknown FOREMKA_MCP_LOG_LEVEL %r; using WARNING", settings.log_level
        )
    anyio.run(_run_stdio, settings)


# ``first_text`` is re-exported for tests that inspect upstream text.
__all__ = ["RedactingFormatter", "build_server", "first_text", "main"]
