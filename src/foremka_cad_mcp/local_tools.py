"""The five local tools: connection diagnostics, lifecycle and files.

All local tools return exactly one ``TextContent`` whose text is a JSON object,
Foremka's own convention.  Errors set ``isError`` and carry
``{"ok": false, "error": "<code>", "message": "<human text>"}``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import types

from .catalog import Catalog
from .cdp import CdpError, resolve_port
from .cdp import zoom as cdp_zoom
from .checkpoints import CheckpointStore
from .config import Settings
from .discovery import read_endpoint, settings_file
from .elicit import confirm
from .fmk import FmkError, inspect_fmk
from .late import LateResultMailbox
from .process import OPENABLE_EXTENSIONS, ForemkaProcess, LaunchError
from .redact import redact, redact_value
from .upstream import (
    UpstreamClient,
    UpstreamError,
    UpstreamUnavailable,
    result_json,
)

logger = logging.getLogger(__name__)

STATUS_TIMEOUT_S = 10.0
MAX_FILE_BYTES = 1024**3
UP_AXIS_VALUES = ("keep", "+Z", "-Z", "+Y", "-Y", "+X", "-X")
VIEW_FACE_VALUES = (
    "front",
    "back",
    "left",
    "right",
    "top",
    "bottom",
    "top-front-left",
    "top-front-right",
)
MINUS_SIGN = "\u2212"

WELCOME_TITLES = ("witaj w foremce", "welcome to foremka")
LAYOUT_TITLES = ("wybierz układ interfejsu", "choose interface layout", "choose a layout")
STARTUP_DIALOG_ATTEMPTS = 5

NOT_RUNNING_MESSAGE = "Foremka CAD is not running. Call foremka_launch (or start Foremka yourself) and retry."

MISSING = object()


@dataclass
class AppContext:
    settings: Settings
    upstream: UpstreamClient
    process: ForemkaProcess
    catalog: Catalog
    mailbox: LateResultMailbox | None = None
    checkpoints: CheckpointStore | None = None
    last_auto_checkpoint: float | None = None
    last_viewport: dict | None = None
    refresh_catalog: Callable[[], Awaitable[None]] | None = None


class ToolError(Exception):
    """A tool failure that maps to an error result with a code."""

    def __init__(self, code: str, message: str, **extra: Any) -> None:
        text = redact(message)
        super().__init__(text)
        self.code = code
        self.message = text
        self.extra = extra


class InvalidArguments(ToolError):
    def __init__(self, message: str) -> None:
        super().__init__("invalid_arguments", message)


# --------------------------------------------------------------------- results


OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["ok"],
    "properties": {"ok": {"type": "boolean"}},
    "additionalProperties": True,
}


def text_result(payload: dict, *, is_error: bool = False) -> types.CallToolResult:
    # The text block and the structured block carry exactly the same JSON (V2-T14).
    structured = redact_value(payload)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(structured, ensure_ascii=False))],
        structuredContent=structured,
        isError=is_error,
    )


def ok(payload: dict) -> types.CallToolResult:
    return text_result(payload)


def error_result(code: str, message: str, **extra: Any) -> types.CallToolResult:
    payload: dict[str, Any] = {
        "ok": False,
        "error": code,
        "message": redact(message),
    }
    payload.update(extra)
    # Nested diagnostics (ui_state, endpoint data, log tails) may quote the token.
    return text_result(redact_value(payload), is_error=True)


def payload_of(result: types.CallToolResult) -> dict:
    """Parse the JSON object out of a local tool result."""
    for item in result.content:
        if isinstance(item, types.TextContent):
            try:
                data = json.loads(item.text)
            except ValueError:
                return {}
            return data if isinstance(data, dict) else {}
    return {}


# ---------------------------------------------------------------- definitions


def _annotations(**kwargs: Any) -> types.ToolAnnotations:
    return types.ToolAnnotations(**kwargs)


LOCAL_TOOL_DEFS: list[types.Tool] = [
    types.Tool(
        name="foremka_connection",
        title="Foremka connection diagnostics",
        description=(
            "Diagnose the connection to Foremka CAD on this computer: whether the program is "
            "installed and running, where its mcp-local.json is, the MCP endpoint and port, "
            "whether the editor tab is connected, the open project and whether it has unsaved "
            "changes. Read-only; it never starts Foremka. Never returns the access token."
        ),
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_launch",
        title="Launch Foremka CAD",
        description=(
            "Start the Foremka CAD desktop program on this computer and, by default, wait until "
            "its editor tab is connected and ready for the other tools. If Foremka is already "
            "running nothing new is started. Optionally open a .fmk project or import a "
            ".step/.stp/.iges/.igs model once it is ready."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "wait": {
                    "type": "boolean",
                    "default": True,
                    "description": "Wait until the editor tab is connected",
                },
                "timeout_s": {
                    "type": "number",
                    "minimum": 5,
                    "maximum": 300,
                    "default": 60,
                },
                "file": {
                    "type": "string",
                    "description": (
                        "Optional absolute path of a .fmk/.step/.stp/.iges/.igs file to open "
                        "(same rules as foremka_open_file)"
                    ),
                },
                "dismiss_welcome": {
                    "type": "boolean",
                    "default": True,
                    "description": (
                        "After the editor is ready, close Foremka's startup/welcome dialog when it "
                        "is open (it covers the workspace). Never closes other dialogs."
                    ),
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    ),
    types.Tool(
        name="foremka_shutdown",
        title="Shut down Foremka CAD",
        description=(
            "Quit the Foremka CAD program, but only when this MCP server started it. Refuses "
            "when the user's own Foremka session is running, and refuses to quit with unsaved "
            "changes unless force is true (the user must have agreed: the open document is "
            "then replaced with a new empty one, so unsaved changes are lost). With force it "
            "discards through Foremka's own File > New flow so the app can exit cleanly and "
            "keep its window geometry; a hard kill restores the saved window-state.json "
            "afterwards."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "force": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Quit even with unsaved changes (they are only recoverable from "
                        "Foremka's crash-recovery prompt)"
                    ),
                }
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_camera",
        title="Frame or zoom the 3D view",
        description=(
            "Move the editor camera without touching the model: fit the whole model (optionally "
            "with a margin), jump to a standard view, or zoom by a factor. Fit and standard views "
            "use Foremka's own view commands. Zoom and fit margin use Chromium mouse-wheel events "
            "and therefore need the opt-in DevTools port (FOREMKA_CDP_PORT=...); without it they "
            "return cdp_not_enabled with a hint. Foremka 0.4.35 ignores view commands in some "
            "workspaces (notably simulation); the result reports when the camera did not change."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["fit", "face", "home", "zoom"],
                    "default": "fit",
                    "description": "fit the model, look at a standard face, reset to home, or zoom",
                },
                "face": {
                    "type": "string",
                    "enum": list(VIEW_FACE_VALUES),
                    "description": "action=face: which standard view to use",
                },
                "margin": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 0.45,
                    "default": 0,
                    "description": (
                        "action=fit: extra space around the model as a fraction of the frame "
                        "(needs FOREMKA_CDP_PORT because Foremka's fit has no margin option)"
                    ),
                },
                "zoom": {
                    "type": "number",
                    "minimum": 0.1,
                    "maximum": 20,
                    "default": 1.2,
                    "description": (
                        "action=zoom: factor, >1 zooms in and <1 zooms out (needs FOREMKA_CDP_PORT)"
                    ),
                },
                "tab": {"type": "string", "description": "Editor tab from status"},
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
        ),
    ),
    types.Tool(
        name="foremka_open_file",
        title="Open a project or import a model",
        description=(
            "Open a .fmk project from disk in the running Foremka editor, or import a STEP/IGES "
            "model through Foremka's insert-model panel (up axis, place on ground, centre). "
            "Replaces the currently open document; refuses to discard unsaved changes unless "
            "discard is true. Starts Foremka first when autostart is enabled."
        ),
        inputSchema={
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {
                    "type": "string",
                    "description": ("Absolute path to a .fmk project or a .step/.stp/.iges/.igs model"),
                },
                "discard": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        ".fmk only: open even if the current project has unsaved changes "
                        "(the user must have agreed)"
                    ),
                },
                "up_axis": {
                    "type": "string",
                    "enum": list(UP_AXIS_VALUES),
                    "default": "keep",
                    "description": (
                        "STEP/IGES only: which model axis is up. 'keep' leaves Foremka's default"
                    ),
                },
                "place_on_ground": {
                    "type": "boolean",
                    "default": False,
                    "description": "STEP/IGES only",
                },
                "center": {
                    "type": "boolean",
                    "default": False,
                    "description": "STEP/IGES only: centre on the origin",
                },
                "timeout_s": {
                    "type": "number",
                    "minimum": 2,
                    "maximum": 120,
                    "default": 20,
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    ),
    types.Tool(
        name="foremka_inspect_fmk",
        title="Inspect a .fmk file offline",
        description=(
            "Read a Foremka .fmk project file from disk without starting Foremka: format and "
            "schema versions, feature/body counts, feature labels, parameters, blob kinds and "
            "the archive's SHA-256 integrity check. Read-only; nothing is extracted to disk."
        ),
        inputSchema={
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string"},
                "max_features": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "default": 500,
                },
            },
            "additionalProperties": False,
        },
        outputSchema=OUTPUT_SCHEMA,
        annotations=_annotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
    ),
]


# ----------------------------------------------------------------- validation


def _reject_unknown(arguments: dict, allowed: set[str]) -> None:
    """Enforce ``additionalProperties: false`` for a local tool."""
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise InvalidArguments(
            f"unexpected argument(s): {', '.join(unknown)}; allowed: {', '.join(sorted(allowed)) or 'none'}"
        )


def _as_bool(arguments: dict, key: str, default: bool) -> bool:
    if key not in arguments:
        return default
    value = arguments[key]
    if isinstance(value, bool):
        return value
    raise InvalidArguments(f"{key} must be a boolean")


def _as_number(arguments: dict, key: str, default: float, minimum: float, maximum: float) -> float:
    if key not in arguments:
        return default
    value = arguments[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArguments(f"{key} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise InvalidArguments(f"{key} must be a finite number")
    if number < minimum or number > maximum:
        raise InvalidArguments(f"{key} must be between {minimum:g} and {maximum:g}")
    return number


def _as_int(arguments: dict, key: str, default: int, minimum: int, maximum: int) -> int:
    if key not in arguments:
        return default
    value = arguments[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidArguments(f"{key} must be an integer")
    if value < minimum or value > maximum:
        raise InvalidArguments(f"{key} must be between {minimum} and {maximum}")
    return value


def _as_str(arguments: dict, key: str, default: str | None = None) -> str | None:
    if key not in arguments:
        return default
    value = arguments[key]
    if not isinstance(value, str):
        raise InvalidArguments(f"{key} must be a string")
    return value


def _validate_openable(path_value: object) -> Path:
    if not isinstance(path_value, str) or not path_value.strip():
        raise InvalidArguments("path is required")
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        raise InvalidArguments("path must be an absolute path")
    if not path.exists():
        raise ToolError("file_not_found", f"no such file: {path}")
    if not path.is_file():
        raise InvalidArguments(f"{path} is not a regular file")
    if path.suffix.lower() not in OPENABLE_EXTENSIONS:
        raise ToolError(
            "unsupported_file_type",
            f"{path.suffix or 'no extension'} is not one of {', '.join(sorted(OPENABLE_EXTENSIONS))}",
        )
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ToolError("file_not_found", f"cannot stat {path}: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise InvalidArguments("the file is larger than 1 GiB")
    return path


# ------------------------------------------------------------ upstream helpers


def _version_label(status: dict) -> str | None:
    version = status.get("version")
    if isinstance(version, dict):
        label = version.get("build") or version.get("app")
        return label if isinstance(label, str) else None
    return version if isinstance(version, str) else None


async def _status_snapshot(ctx: AppContext, timeout_s: float = STATUS_TIMEOUT_S) -> dict | None:
    """Call ``status``; return None when the upstream cannot answer in time."""
    try:
        async with asyncio.timeout(timeout_s):
            return result_json(await ctx.upstream.call_tool("status", {}))
    except (UpstreamError, TimeoutError):
        return None


async def _ensure_running(ctx: AppContext, file: Path | None = None) -> tuple[dict, bool]:
    """Return ``(status, launched_with_file)``, starting Foremka when needed.

    When a new Foremka process is started, *file* is passed to the launcher:
    0.4.35 opens startup arguments reliably, while forwarding to a running
    instance is queued and may never be consumed.
    """
    try:
        return result_json(await ctx.upstream.call_tool("status", {})), False
    except UpstreamUnavailable:
        settings = ctx.settings
        if not settings.autostart or settings.launcher is None:
            raise ToolError("foremka_not_running", NOT_RUNNING_MESSAGE) from None
        owned_before = ctx.process.started_pid is not None
        listening_before = await asyncio.to_thread(ctx.process.backend_listening)
        await ctx.process.ensure_running(
            ctx.upstream,
            settings.start_timeout_s,
            files=[str(file)] if file is not None else None,
        )
        launched_with_file = file is not None and not owned_before and not listening_before
        try:
            return (
                result_json(await ctx.upstream.call_tool("status", {})),
                launched_with_file,
            )
        except UpstreamUnavailable:
            raise ToolError("foremka_not_running", NOT_RUNNING_MESSAGE) from None


async def _connection_payload(ctx: AppContext) -> dict:
    settings = ctx.settings
    path = settings_file(settings)
    try:
        found = path.exists()
    except OSError:
        found = False
    endpoint = read_endpoint(settings)
    listening = await asyncio.to_thread(ctx.process.backend_listening)
    status = await _status_snapshot(ctx) if listening else None
    status_data = status or {}
    server_info = ctx.upstream.server_info or {}
    endpoint_payload = None
    if endpoint is not None:
        endpoint_payload = {
            "url": endpoint.url,
            "port": endpoint.port,
            "source": endpoint.source,
        }
    upstream_server = None
    if server_info:
        upstream_server = {
            "name": server_info.get("name"),
            "version": server_info.get("version"),
            "protocolVersion": ctx.upstream.protocol_version,
        }
    return {
        "ok": True,
        "installed": settings.launcher is not None,
        "launcher": str(settings.launcher) if settings.launcher is not None else None,
        "user_data_dir": str(settings.user_data_dir),
        "settings_file": str(path),
        "settings_file_found": found,
        "endpoint": endpoint_payload,
        "token_present": bool(endpoint is not None and endpoint.token),
        "backend_listening": listening,
        "editor_connected": status_data.get("connected") if status is not None else None,
        "project": status_data.get("project") if status is not None else None,
        "unsaved_changes": (bool(status_data.get("unsavedChanges", False)) if status is not None else None),
        "foremka_version": _version_label(status_data) if status is not None else None,
        "upstream_server": upstream_server,
        "started_by_this_server": ctx.process.started_pid is not None,
        "pid": ctx.process.started_pid,
        "tools_source": ctx.catalog.source,
        "upstream_tool_count": len(ctx.catalog.tools),
        "autostart": settings.autostart,
    }


def _ui_state_dialogs(state: dict) -> list[dict]:
    dialogs = state.get("dialogs")
    if not isinstance(dialogs, list):
        return []
    return [dialog for dialog in dialogs if isinstance(dialog, dict)]


def _controls(dialog: dict) -> list[dict]:
    controls = dialog.get("controls")
    if not isinstance(controls, list):
        return []
    return [control for control in controls if isinstance(control, dict)]


def _option_text(option: Any) -> str | None:
    if isinstance(option, str):
        return option
    if isinstance(option, dict):
        for key in ("label", "text", "value", "name"):
            value = option.get(key)
            if isinstance(value, str):
                return value
    return None


def _axis_select(dialog: dict) -> dict | None:
    for control in _controls(dialog):
        if control.get("kind") != "select":
            continue
        options = control.get("options")
        if not isinstance(options, list):
            continue
        for option in options:
            text = _option_text(option)
            if text is not None and text.startswith("+Z"):
                return control
    return None


def _primary_control(dialog: dict) -> dict | None:
    for control in _controls(dialog):
        if control.get("primary") is True:
            return control
    return None


def _find_import_dialog(state: dict) -> dict | None:
    for dialog in _ui_state_dialogs(state):
        if _axis_select(dialog) is not None and _primary_control(dialog) is not None:
            return dialog
    return None


def _match_axis_option(options: list, up_axis: str) -> str | None:
    for option in options:
        text = _option_text(option)
        if text is None:
            continue
        normalized = text.replace(MINUS_SIGN, "-")
        if normalized == up_axis or normalized.startswith(up_axis + " "):
            return text
    return None


def _operations(doc: dict) -> list[dict]:
    for key in ("operations", "entries", "items", "history", "steps"):
        value = doc.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _operation_ids(doc: dict) -> set[Any]:
    return {op.get("id") for op in _operations(doc) if op.get("id") is not None}


async def _ui(ctx: AppContext, action: str, **params: Any) -> dict:
    payload: dict[str, Any] = {"action": action}
    payload.update(params)
    doc = result_json(await ctx.upstream.call_tool("ui", payload))
    if doc.get("ok") is False:
        raise ToolError("open_failed", str(doc.get("error") or f"ui {action} failed"), ui_state=doc)
    return doc


async def _wait_import_dialog(ctx: AppContext, timeout_s: float) -> dict:
    deadline = time.monotonic() + timeout_s
    last_state: dict | None = None
    while True:
        last_state = await _ui(ctx, "state")
        dialog = _find_import_dialog(last_state)
        if dialog is not None:
            return dialog
        if time.monotonic() >= deadline:
            raise ToolError(
                "import_dialog_not_found",
                "Foremka did not show its model-insert panel in time",
                ui_state=last_state,
            )
        await asyncio.sleep(0.5)


async def _escape(ctx: AppContext) -> None:
    try:
        await _ui(ctx, "key", key="Escape")
    except (ToolError, UpstreamError, TimeoutError):
        logger.debug("could not close the import panel with Escape", exc_info=True)


# ------------------------------------------------------------ startup dialogs


def _dialog_title(dialog: dict) -> str:
    title = dialog.get("title")
    return title if isinstance(title, str) else ""


def _startup_dialog_kind(dialog: dict) -> str | None:
    title = _dialog_title(dialog).casefold()
    if any(marker in title for marker in WELCOME_TITLES):
        return "welcome"
    if any(marker in title for marker in LAYOUT_TITLES):
        return "layout"
    return None


def _close_button(dialog: dict) -> dict | None:
    for control in _controls(dialog):
        if control.get("kind") != "button":
            continue
        label = control.get("label")
        if isinstance(label, str) and label.casefold().strip() in {"zamknij", "close"}:
            return control
    return _primary_control(dialog)


async def _dismiss_startup_dialogs(ctx: AppContext) -> dict:
    """Close Foremka's own start screen / layout chooser while leaving real prompts alone."""
    dismissed: list[str] = []
    try:
        for _ in range(STARTUP_DIALOG_ATTEMPTS):
            state = await _ui(ctx, "state")
            layout: tuple[str, dict] | None = None
            welcome: tuple[str, dict] | None = None
            for dialog in _ui_state_dialogs(state):
                kind = _startup_dialog_kind(dialog)
                if kind == "layout" and layout is None:
                    layout = (kind, dialog)
                elif kind == "welcome" and welcome is None:
                    welcome = (kind, dialog)
            target = layout or welcome
            if target is None:
                if dismissed:
                    # Closing the layout chooser can reveal the welcome screen a moment later.
                    await asyncio.sleep(0.3)
                    continue
                break
            kind, dialog = target
            title = _dialog_title(dialog) or kind
            if kind == "layout":
                # Escape cancels the chooser and keeps the current/default layout;
                # clicking a primary button would choose a layout for the user.
                await _ui(ctx, "key", key="Escape")
            else:
                button = _close_button(dialog)
                control_id = button.get("id") if button is not None else None
                if isinstance(control_id, str) and control_id:
                    await _ui(ctx, "click", control=control_id)
                else:
                    await _ui(ctx, "key", key="Escape")
            dismissed.append(title)
            await asyncio.sleep(0.2)
        final = await _ui(ctx, "state")
        remaining = [
            _dialog_title(dialog)
            for dialog in _ui_state_dialogs(final)
            if _startup_dialog_kind(dialog) is not None
        ]
        return {"dismissed": dismissed, "remaining": remaining}
    except (ToolError, UpstreamError, TimeoutError) as exc:
        logger.warning("could not dismiss the Foremka start screen: %s", exc)
        return {"dismissed": dismissed, "remaining": [], "error": exc.message if hasattr(exc, "message") else str(exc)}


# --------------------------------------------------------------- camera/view


def _camera_of(payload: dict) -> dict | None:
    camera = payload.get("camera")
    return camera if isinstance(camera, dict) else None


async def _viewport_payload(ctx: AppContext, tab: str | None, timeout_s: float = 15.0) -> dict:
    params: dict[str, Any] = {}
    if tab:
        params["tab"] = tab
    async with asyncio.timeout(timeout_s):
        return result_json(await ctx.upstream.call_tool("viewport", params))


def _camera_signature(camera: dict | None) -> str:
    return json.dumps(camera, sort_keys=True, ensure_ascii=False) if camera else ""


def _cdp_port(ctx: AppContext) -> int | None:
    try:
        return resolve_port(ctx.settings.cdp_port, ctx.settings.user_data_dir)
    except CdpError as exc:
        raise ToolError("cdp_not_enabled", exc.message) from exc


async def _run_camera_command(ctx: AppContext, action: str, face: str | None, tab: str | None) -> str:
    params: dict[str, Any] = {"action": "run"}
    if action == "fit":
        params["command"] = "view.fit"
    elif action == "home":
        params["command"] = "view.home"
    else:
        params["command"] = f"view.face.{face}"
    if tab:
        params["tab"] = tab
    await _ui(ctx, "run", **{key: value for key, value in params.items() if key != "action"})
    command = params["command"]
    return command


# -------------------------------------------------------------------- handlers


async def _handle_connection(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, set())
    return ok(await _connection_payload(ctx))


async def _handle_launch(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"wait", "timeout_s", "file", "dismiss_welcome"})
    wait = _as_bool(arguments, "wait", True)
    timeout_s = _as_number(arguments, "timeout_s", 60, 5, 300)
    dismiss_welcome = _as_bool(arguments, "dismiss_welcome", ctx.settings.dismiss_welcome)
    file_value = arguments.get("file")
    file_path = _validate_openable(file_value) if file_value is not None else None

    try:
        launched, already_running, pid, waited = await ctx.process.start(
            ctx.upstream,
            wait=wait,
            timeout_s=timeout_s,
            files=[str(file_path)] if file_path is not None else None,
        )
    except (LaunchError, ToolError) as exc:
        return error_result(exc.code, exc.message, **exc.extra)

    payload: dict[str, Any] = {
        "ok": True,
        "launched": launched,
        "already_running": already_running,
        "pid": pid,
        "ready": False,
        "waited_s": round(waited, 3),
    }
    connection = await _connection_payload(ctx)
    payload["connection"] = connection
    payload["ready"] = bool(connection.get("editor_connected"))
    if payload["ready"] and dismiss_welcome:
        payload["startup_dialogs"] = await _dismiss_startup_dialogs(ctx)
    if payload["ready"] and ctx.refresh_catalog is not None:
        # A launch is the moment the live catalogue becomes available; refresh it now so
        # clients see real definitions (source "live") instead of waiting for the next call.
        try:
            await ctx.refresh_catalog()
        except Exception:  # a catalogue refresh must never break the launch result
            logger.warning("could not refresh the catalogue after launch", exc_info=True)
    if file_path is None:
        return ok(payload)

    # Opening a file needs a connected editor. With wait=false the launch call
    # returned as soon as the process was spawned, so wait here instead of
    # forwarding a file into a GUI that is still booting. Errors keep the launch
    # metadata above so the caller still learns what was started.
    try:
        if not payload["ready"]:
            waited += await ctx.process.wait_ready(ctx.upstream, timeout_s)
            payload["waited_s"] = round(waited, 3)
            connection = await _connection_payload(ctx)
            payload["connection"] = connection
            payload["ready"] = bool(connection.get("editor_connected"))
            if payload["ready"] and dismiss_welcome:
                payload["startup_dialogs"] = await _dismiss_startup_dialogs(ctx)
            if not payload["ready"]:
                raise ToolError(
                    "foremka_start_timeout",
                    "Foremka started but its editor is not connected yet; retry foremka_open_file "
                    "when status reports connected=true.",
                )
        if launched and file_path is not None:
            # The startup insert-model panel is rendered slightly before its file data
            # is ready; let the editor settle so OK is not clicked too early.
            await asyncio.sleep(2.0)
        # The file was already in the launch argv; do not queue it a second time.
        opened = await _open_file(
            ctx, {"path": str(file_path)}, skip_forward=launched
        )
    except (ToolError, LaunchError) as exc:
        payload["ok"] = False
        payload["error"] = exc.code
        payload["message"] = exc.message
        payload["opened"] = redact_value(
            {"ok": False, "error": exc.code, "message": exc.message, **exc.extra}
        )
        return text_result(payload, is_error=True)
    opened_payload = payload_of(opened)
    payload["opened"] = opened_payload
    payload["ok"] = bool(opened_payload.get("ok"))
    return text_result(payload, is_error=opened.isError)


async def _handle_shutdown(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"force"})
    force = _as_bool(arguments, "force", False)
    pid = ctx.process.started_pid
    if pid is None:
        raise ToolError(
            "not_started_by_this_server",
            "Foremka CAD was not started by this server, so it will not be shut down.",
        )
    listening = await asyncio.to_thread(ctx.process.backend_listening)
    status = await _status_snapshot(ctx) if listening else None
    if not force:
        if listening and status is None:
            raise ToolError(
                "foremka_timeout",
                "Foremka is running but did not answer status, so this server cannot check for "
                "unsaved changes; pass force=true to quit anyway.",
                hint="retry when Foremka is responsive, or pass force=true after the user agreed",
            )
        if status is not None and status.get("unsavedChanges"):
            answer = await confirm(
                ctx, "Foremka ma niezapisane zmiany. Zamknąć program i je odrzucić?"
            )
            if answer is False:
                raise ToolError(
                    "declined_by_user", "the user declined to quit with unsaved changes"
                )
            if answer is None:
                raise ToolError(
                    "unsaved_changes",
                    "Foremka has unsaved changes; save them first or pass force=true.",
                    hint="save_project first, or pass force=true after the user agreed",
                )
            force = True
    discard_path = None
    if force and status is not None and status.get("unsavedChanges"):
        discard_path = await _discard_unsaved_changes(ctx)
    started = time.monotonic()
    signal_used = await ctx.process.shutdown(force=force)
    waited = time.monotonic() - started
    shutdown_info = getattr(ctx.process, "last_shutdown", None) or {}
    restored = bool(shutdown_info.get("window_state_restored"))
    if signal_used == "SIGTERM" and discard_path is not None:
        shutdown_path = "discard_then_sigterm"
    elif signal_used == "SIGTERM":
        shutdown_path = "sigterm"
    elif restored:
        shutdown_path = "window_state_restored_after_sigkill"
    else:
        shutdown_path = "sigkill"
    return ok(
        {
            "ok": True,
            "stopped": True,
            "pid": pid,
            "signal": signal_used,
            "shutdown_path": shutdown_path,
            "clean_exit": signal_used == "SIGTERM",
            "discarded_unsaved_changes": discard_path,
            "window_state_restored": restored,
            "waited_s": round(waited, 3),
        }
    )


NEW_PROJECT_TITLES = ("nowy projekt", "new project")

# Buttons that create the new document. "W nowym oknie" opens another window
# instead of discarding the current document, so it is not a match.
CREATE_NEW_LABELS = ("utwórz nowy", "utworz nowy", "create new")
DISCARD_LABELS = (
    "nie zapisuj",
    "nie zapisuj zmian",
    "odrzuć",
    "odrzuc",
    "bez zapisu",
    "don't save",
    "dont save",
    "discard",
)


def _find_dialog_titled(state: dict, titles: tuple[str, ...]) -> dict | None:
    for dialog in _ui_state_dialogs(state):
        title = _dialog_title(dialog).casefold()
        if any(marker in title for marker in titles):
            return dialog
    return None


def _control_by_label(
    dialog: dict, labels: tuple[str, ...], *, primary: bool | None = None
) -> dict | None:
    for control in _controls(dialog):
        if control.get("kind") != "button":
            continue
        if primary is True and control.get("primary") is not True:
            continue
        label = control.get("label")
        if not isinstance(label, str):
            continue
        folded = label.casefold()
        if any(marker in folded for marker in labels):
            return control
    return None


async def _discard_unsaved_changes(ctx: AppContext) -> str | None:
    """Replace the changed document with a new one through Foremka's own File > New flow.

    ``open_project(new, discard)`` blocks the MCP bridge behind a native confirmation
    (the exact bug this workaround targets), while ``ui run file.new`` returns the
    dialog and its primary "Utwórz nowy" button discards an unsaved project without
    a beforeunload prompt. Saving a copy with ``save_project(path=...)`` does not
    clear ``unsavedChanges``, so it is not an alternative.
    """
    try:
        for _ in range(2):
            state = await _ui(ctx, "state")
            dialog = _find_dialog_titled(state, NEW_PROJECT_TITLES)
            if dialog is None:
                state = await _ui(ctx, "run", command="file.new")
                dialog = _find_dialog_titled(state, NEW_PROJECT_TITLES)
            if dialog is None:
                return None
            create = _control_by_label(dialog, CREATE_NEW_LABELS, primary=True)
            if create is None:
                create = _control_by_label(dialog, CREATE_NEW_LABELS)
            control_id = create.get("id") if create is not None else None
            if not isinstance(control_id, str) or not control_id:
                return None
            await _ui(ctx, "click", control=control_id)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                status = await _status_snapshot(ctx, timeout_s=2.0)
                if status is not None and not status.get("unsavedChanges"):
                    return "file.new (Utwórz nowy)"
                # A saved project may ask "save changes?" here; choose discard if offered.
                try:
                    current = await _ui(ctx, "state")
                except (ToolError, UpstreamError, TimeoutError):
                    current = {}
                save_dialog = _find_dialog_titled(
                    current, ("zapisać", "save changes", "niezapisane")
                )
                if save_dialog is not None:
                    discard = _control_by_label(save_dialog, DISCARD_LABELS)
                    discard_id = discard.get("id") if discard is not None else None
                    if isinstance(discard_id, str) and discard_id:
                        await _ui(ctx, "click", control=discard_id)
                await asyncio.sleep(0.2)
            return None
    except (ToolError, UpstreamError, TimeoutError):
        logger.warning("could not discard unsaved changes through file.new", exc_info=True)
        return None
    return None


async def _handle_open_file(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    return await _open_file(ctx, arguments, skip_forward=False)


async def _open_file(
    ctx: AppContext, arguments: dict, *, skip_forward: bool
) -> types.CallToolResult:
    _reject_unknown(
        arguments,
        {"path", "discard", "up_axis", "place_on_ground", "center", "timeout_s"},
    )
    path = _validate_openable(arguments.get("path", MISSING))
    discard = _as_bool(arguments, "discard", False)
    up_axis = _as_str(arguments, "up_axis", "keep") or "keep"
    if up_axis not in UP_AXIS_VALUES:
        raise InvalidArguments(f"up_axis must be one of {', '.join(UP_AXIS_VALUES)}")
    place_on_ground = _as_bool(arguments, "place_on_ground", False)
    center = _as_bool(arguments, "center", False)
    timeout_s = _as_number(arguments, "timeout_s", 20, 2, 120)

    status, launched_with_file = await _ensure_running(ctx, path)
    forward = not (skip_forward or launched_with_file)
    if path.suffix.lower() == ".fmk":
        return await _open_project(ctx, path, discard, status, timeout_s, forward=forward)
    return await _open_model(
        ctx, path, up_axis, place_on_ground, center, timeout_s, forward=forward
    )


async def _open_project(
    ctx: AppContext,
    path: Path,
    discard: bool,
    status: dict,
    timeout_s: float,
    *,
    forward: bool = True,
) -> types.CallToolResult:
    if status.get("unsavedChanges") and not discard:
        answer = await confirm(
            ctx, f"Projekt ma niezapisane zmiany. Otworzyć {path.name} i je odrzucić?"
        )
        if answer is True:
            discard = True
        elif answer is False:
            raise ToolError(
                "declined_by_user", "the user declined to discard unsaved changes"
            )
        else:
            raise ToolError(
                "unsaved_changes",
                "The open Foremka project has unsaved changes; save it first or pass discard=true "
                "after the user agreed.",
                hint="save_project first, or pass discard=true after the user agreed",
            )
    if forward:
        await ctx.process.forward_file(path)
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            current = result_json(await ctx.upstream.call_tool("status", {}))
        except UpstreamError:
            current = None
        if current is not None:
            project = current.get("project")
            if project == path.stem:
                return ok(
                    {
                        "ok": True,
                        "kind": "project",
                        "project": project,
                        "bodies": current.get("bodies") or [],
                    }
                )
            if project != status.get("project") and current.get("connected"):
                return ok(
                    {
                        "ok": True,
                        "kind": "project",
                        "project": project,
                        "bodies": current.get("bodies") or [],
                    }
                )
        if time.monotonic() >= deadline:
            raise ToolError(
                "open_failed",
                f"Foremka did not open {path.name} within {timeout_s:g} s",
            )
        await asyncio.sleep(0.5)


async def _open_model(
    ctx: AppContext,
    path: Path,
    up_axis: str,
    place_on_ground: bool,
    center: bool,
    timeout_s: float,
    *,
    forward: bool = True,
) -> types.CallToolResult:
    before = result_json(await ctx.upstream.call_tool("history", {"action": "list"}))
    before_ids = _operation_ids(before)
    if forward:
        await ctx.process.forward_file(path)
    try:
        dialog = await _wait_import_dialog(ctx, timeout_s)
        select = _axis_select(dialog)
        primary = _primary_control(dialog)
        if up_axis != "keep":
            if select is None:  # pragma: no cover - guaranteed by _find_import_dialog
                raise ToolError("import_dialog_not_found", "the insert panel has no up-axis list")
            options = select.get("options") or []
            value = _match_axis_option(options, up_axis)
            if value is None:
                raise ToolError("open_failed", f"the insert panel offers no {up_axis} up axis")
            select_id = select.get("id")
            if not isinstance(select_id, str) or not select_id:
                raise ToolError("open_failed", "the insert panel's up-axis list has no control id")
            await _ui(ctx, "set", control=select_id, value=value)
        checkboxes = [c for c in _controls(dialog) if c.get("kind") == "checkbox"]
        for index, wanted in ((0, place_on_ground), (1, center)):
            if index < len(checkboxes):
                checkbox = checkboxes[index]
                if bool(checkbox.get("checked", False)) != wanted:
                    checkbox_id = checkbox.get("id")
                    if not isinstance(checkbox_id, str) or not checkbox_id:
                        raise ToolError("open_failed", "an insert-panel checkbox has no control id")
                    await _ui(ctx, "click", control=checkbox_id)
        if primary is None:  # pragma: no cover - guaranteed by _find_import_dialog
            raise ToolError("import_dialog_not_found", "the insert panel has no OK button")
        primary_id = primary.get("id")
        if not isinstance(primary_id, str) or not primary_id:
            raise ToolError("open_failed", "the insert panel's OK button has no control id")
        await _ui(ctx, "click", control=primary_id)
        after = result_json(await ctx.upstream.call_tool("history", {"action": "list"}))
        new_operations = [
            operation for operation in _operations(after) if operation.get("id") not in before_ids
        ]
        measured = result_json(await ctx.upstream.call_tool("measure", {}))
        # The editor finishes the import asynchronously after OK; poll briefly so a
        # fast caller does not see an empty document.
        deadline = time.monotonic() + min(timeout_s, 30.0)
        while not new_operations and not (measured.get("bodies") or []):
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.5)
            after = result_json(await ctx.upstream.call_tool("history", {"action": "list"}))
            new_operations = [
                operation
                for operation in _operations(after)
                if operation.get("id") not in before_ids
            ]
            measured = result_json(await ctx.upstream.call_tool("measure", {}))
        return ok(
            {
                "ok": True,
                "kind": "import",
                "operations": new_operations,
                "bodies": measured.get("bodies") or [],
            }
        )
    except BaseException:
        await _escape(ctx)
        raise


async def _handle_camera(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"action", "face", "margin", "zoom", "tab"})
    action = _as_str(arguments, "action", "fit") or "fit"
    if action not in {"fit", "face", "home", "zoom"}:
        raise InvalidArguments("action must be one of fit, face, home, zoom")
    face = _as_str(arguments, "face", "front") or "front"
    if action == "face" and face not in VIEW_FACE_VALUES:
        raise InvalidArguments(f"face must be one of {', '.join(VIEW_FACE_VALUES)}")
    margin = _as_number(arguments, "margin", 0.0, 0, 0.45)
    zoom_factor = _as_number(arguments, "zoom", 1.2, 0.1, 20)
    tab = _as_str(arguments, "tab")
    if tab == "":
        tab = None

    await _ensure_running(ctx)
    try:
        before = await _viewport_payload(ctx, tab)
    except (UpstreamError, TimeoutError):
        before = {}
    camera_before = _camera_of(before)
    state = await _ui(ctx, "state", **({"tab": tab} if tab else {}))
    workspace = state.get("workspace") if isinstance(state.get("workspace"), str) else None

    command: str | None = None
    notches = 0
    cdp_used = False
    warnings: list[str] = []
    if action == "zoom":
        port = _cdp_port(ctx)
        if port is None:
            raise ToolError(
                "cdp_not_enabled",
                "Camera zoom by a factor needs the DevTools connection, which is off by default.",
                hint=(
                    "restart Foremka with FOREMKA_CDP_PORT=<free port> (or add "
                    "--remote-debugging-port=<free port> to FOREMKA_EXTRA_ARGS), then relaunch it "
                    "through foremka_launch; use action=fit/face without DevTools"
                ),
            )
        try:
            notches = await cdp_zoom(port, zoom_factor)
            cdp_used = True
        except CdpError as exc:
            raise ToolError("cdp_unavailable", exc.message) from exc
        await asyncio.sleep(0.4)
    else:
        command = await _run_camera_command(ctx, action, None if action != "face" else face, tab)
        if action == "fit" and margin > 0:
            port = _cdp_port(ctx)
            if port is None:
                warnings.append(
                    "margin was not applied: Foremka's view.fit has no margin option and "
                    "FOREMKA_CDP_PORT is not set"
                )
            else:
                try:
                    notches = await cdp_zoom(port, 1.0 + margin * 2.0)
                    cdp_used = True
                except CdpError as exc:
                    warnings.append(f"margin was not applied: {exc}")
        await asyncio.sleep(0.4)

    try:
        after = await _viewport_payload(ctx, tab)
    except (UpstreamError, TimeoutError):
        after = {}
    camera_after = _camera_of(after)
    changed = _camera_signature(camera_before) != _camera_signature(camera_after)
    if action != "zoom" and camera_before and camera_after and not changed:
        warnings.append(
            "the camera did not change: Foremka 0.4.35 ignores view commands in some "
            f"workspaces (current: {workspace or 'unknown'}); switch with the workspace tool "
            "or call viewport to see what the editor shows"
        )
    payload: dict[str, Any] = {
        "ok": True,
        "action": action,
        "command": command,
        "workspace": workspace,
        "camera_before": camera_before,
        "camera_after": camera_after,
        "changed": changed,
        "cdp_used": cdp_used,
        "zoom_notches": notches,
        "warnings": warnings,
    }
    if action == "fit":
        payload["margin"] = margin
    if action == "face":
        payload["face"] = face
    return ok(payload)


async def _handle_inspect_fmk(ctx: AppContext, arguments: dict) -> types.CallToolResult:
    _reject_unknown(arguments, {"path", "max_features"})
    path_value = arguments.get("path")
    if not isinstance(path_value, str) or not path_value.strip():
        raise InvalidArguments("path is required")
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        raise InvalidArguments("path must be an absolute path")
    if not path.is_file():
        raise ToolError("file_not_found", f"no such file: {path}")
    max_features = _as_int(arguments, "max_features", 500, 1, 5000)
    data = await asyncio.to_thread(inspect_fmk, path, max_features)
    return ok(data)


Handler = Callable[[AppContext, dict], Awaitable[types.CallToolResult]]

LOCAL_HANDLERS: dict[str, Handler] = {
    "foremka_connection": _handle_connection,
    "foremka_launch": _handle_launch,
    "foremka_shutdown": _handle_shutdown,
    "foremka_camera": _handle_camera,
    "foremka_open_file": _handle_open_file,
    "foremka_inspect_fmk": _handle_inspect_fmk,
}

# v2 tools register themselves here to avoid an import cycle with tools_v2.
EXTRA_HANDLERS: dict[str, Handler] = {}


def register_handlers(handlers: dict[str, Handler]) -> None:
    EXTRA_HANDLERS.update(handlers)


async def dispatch_local(ctx: AppContext, name: str, arguments: dict) -> types.CallToolResult:
    """Run a local tool, turning known failures into error results."""
    handler = LOCAL_HANDLERS.get(name) or EXTRA_HANDLERS.get(name)
    if handler is None:
        from . import tools_v2  # noqa: F401 - import registers the v2 handlers

        handler = EXTRA_HANDLERS.get(name)
    if handler is None:
        return error_result("invalid_arguments", f"unknown tool {name!r}")
    try:
        return await handler(ctx, arguments or {})
    except ToolError as exc:
        return error_result(exc.code, exc.message, **exc.extra)
    except LaunchError as exc:
        return error_result(exc.code, exc.message, **exc.extra)
    except FmkError as exc:
        return error_result(exc.code, exc.message)
    except UpstreamError as exc:
        return error_result(exc.code, exc.message)
    except TimeoutError:
        return error_result("foremka_timeout", "Foremka did not answer in time")
