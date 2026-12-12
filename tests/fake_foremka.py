"""In-process fake of Foremka's built-in local MCP server.

It implements the upstream contract:
POST only, ``/api/mcp``, Bearer auth, loopback Host check, no foreign Origin,
202 for notifications, and SSE for ``tools/call`` with an event-stream Accept.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import zipfile
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

REPO_ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_TOOLS = REPO_ROOT / "tests" / "fixtures" / "upstream_tools_synthetic.json"

DEFAULT_TOKEN = "fml_" + "a" * 40
TOKEN_LENGTH = 43


def text_result(obj: dict) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False)}]}


IMAGE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def write_synthetic_fmk(path: Path, state: dict | None = None) -> Path:
    """Write a minimal valid .fmk archive (synthetic, our own content)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    document_state = {
        "features": [],
        "bodies": [],
        "sketches": [],
        "parameters": [],
        "materials": [],
        "components": [],
    }
    if state:
        document_state.update(state)
    manifest = {
        "fileFormatVersion": 1,
        "document": {
            "schemaVersion": 1,
            "id": "00000000-0000-4000-8000-000000000000",
            "savedWith": {"app": "desktop", "version": "0.4.35", "channel": "stable"},
            "state": document_state,
        },
    }
    members = {
        "manifest.json": json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
        "blobs/0.brep": b"CASCADE Topology V3\n1\n2\n0\n",
    }
    integrity = {
        "algorithm": "SHA-256",
        "files": {
            name: hashlib.sha256(data).hexdigest() for name, data in members.items()
        },
    }
    members["integrity.json"] = json.dumps(integrity).encode("utf-8")
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        pass


class FakeForemka:
    def __init__(self, user_data_dir: Path, token: str | None = None) -> None:
        self.user_data_dir = Path(user_data_dir)
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.token = token or DEFAULT_TOKEN
        self.requests: list[dict] = []
        self.responses: dict[str, Any] = {}
        self.fail_queue: list[int] = []
        self.delay_s = 0.0
        self.sse = True
        self.extra_tools: list[dict] | None = None
        self.instructions = "Fake Foremka instructions."
        self.fmk_writer: Callable[[Path, dict], None] | None = None
        self._server = _QuietServer(("127.0.0.1", 0), self._make_handler())
        self._server.daemon_threads = True
        self._server.fake = self  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None
        self.port = int(self._server.server_address[1])

    # ------------------------------------------------------------ lifecycle

    def __enter__(self) -> Self:
        self.write_settings()
        self._thread = threading.Thread(target=self._server.serve_forever, name="fake-foremka", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __iter__(self):  # allows: with FakeForemka(dir) as (url, port, token, user_data_dir)
        return iter((self.url, self.port, self.token, self.user_data_dir))

    # -------------------------------------------------------------- helpers

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/mcp"

    def write_settings(self) -> Path:
        path = self.user_data_dir / "mcp-local.json"
        path.write_text(json.dumps({"port": self.port, "token": self.token}), encoding="utf-8")
        return path

    def rotate_token(self) -> str:
        self.token = "fml_" + "b" * TOKEN_LENGTH
        self.write_settings()
        return self.token

    def set_response(self, name: str, result: dict) -> None:
        """Set the raw ``result`` object returned by ``tools/call <name>``."""
        self.responses[name] = result

    def set_json(self, name: str, payload: dict) -> None:
        self.responses[name] = text_result(payload)

    def set_json_callable(self, name: str, fn: Callable[[dict], dict]) -> None:
        self.responses[name] = lambda arguments: text_result(fn(arguments))

    def fail_next(self, status_code: int, times: int = 1) -> None:
        self.fail_queue.extend([status_code] * times)

    def requests_for(self, method: str) -> list[dict]:
        return [request for request in self.requests if request["body"].get("method") == method]

    def reset_requests(self) -> None:
        self.requests.clear()

    def tools_snapshot(self) -> list[dict]:
        if self.extra_tools is not None:
            return self.extra_tools
        return json.loads(SYNTHETIC_TOOLS.read_text(encoding="utf-8"))["tools"]

    # -------------------------------------------------------------- handler

    def resolve(self, name: str, arguments: dict) -> dict:
        if name in self.responses:
            entry = self.responses[name]
            return entry(arguments) if callable(entry) else entry
        if name == "status":
            return text_result(
                {
                    "connected": True,
                    "project": "(project not saved yet)",
                    "bodies": [],
                    "version": {"build": "0.4.35"},
                }
            )
        if name == "history":
            return text_result({"ok": True, "operations": [], "marker": "at the end"})
        if name == "measure":
            return text_result({"bodies": []})
        if name == "ui":
            return text_result({"ok": True, "workspace": "solid", "mode": "modeling", "dialogs": []})
        if name == "views":
            return {
                "content": [
                    {"type": "text", "text": json.dumps({"ok": True})},
                    {"type": "image", "data": IMAGE_PNG, "mimeType": "image/png"},
                ]
            }
        if name == "save_project":
            return self.save_project(arguments)
        return text_result({"ok": True, "tool": name, "arguments": arguments})

    def save_project(self, arguments: dict) -> dict:
        raw = arguments.get("path")
        if not isinstance(raw, str):
            return text_result({"ok": True, "saved": "store"})
        path = Path(raw)
        if path.exists() and not arguments.get("overwrite"):
            return text_result({"ok": False, "error": "file exists; pass overwrite"})
        if self.fmk_writer is not None:
            self.fmk_writer(path, arguments)
        else:
            write_synthetic_fmk(path)
        return text_result({"ok": True, "path": str(path), "bytes": path.stat().st_size})

    def _make_handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:  # silence the default stderr log
                pass

            # ------------------------------------------------------- helpers

            def _send_json(
                self,
                status: int,
                payload: dict | list,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for key, value in (extra_headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _send_sse(self, status: int, body: str) -> None:
                raw = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> Any:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))

            # -------------------------------------------------------- verbs

            def do_GET(self) -> None:
                self._send_json(
                    405,
                    {"error": {"code": -32600, "message": "tylko POST"}},
                    {"Allow": "POST"},
                )

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0].rstrip("/")
                if path != "/api/mcp":
                    self._send_json(404, {"error": {"code": -32601, "message": "not found"}})
                    return
                host = self.headers.get("Host", "")
                allowed = {f"127.0.0.1:{fake.port}", f"localhost:{fake.port}"}
                if host not in allowed:
                    self._send_json(403, {"error": {"message": "zły nagłówek Host"}})
                    return
                if self.headers.get("Origin"):
                    self._send_json(403, {"error": {"message": "obcy Origin"}})
                    return
                if self.headers.get("Authorization") != f"Bearer {fake.token}":
                    self._send_json(
                        401,
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {
                                "code": -32600,
                                "message": "brak ważnego tokenu programu Foremka",
                            },
                        },
                        {"WWW-Authenticate": 'Bearer realm="foremka-local"'},
                    )
                    return
                try:
                    payload = self._read_json()
                except ValueError:
                    self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700}})
                    return
                if fake.delay_s:
                    time.sleep(fake.delay_s)
                headers = {
                    key: value for key, value in self.headers.items() if key.lower() != "authorization"
                }
                for message in payload if isinstance(payload, list) else [payload]:
                    if isinstance(message, dict):
                        fake.requests.append({"path": path, "headers": headers, "body": message})
                if fake.fail_queue:
                    status = fake.fail_queue.pop(0)
                    self._send_json(
                        status,
                        {"error": {"message": f"fake failure {status} for {fake.token}"}},
                    )
                    return
                responses = []
                for message in payload if isinstance(payload, list) else [payload]:
                    if not isinstance(message, dict):
                        responses.append({"jsonrpc": "2.0", "id": None, "error": {"code": -32600}})
                        continue
                    answer = self._handle_message(message)
                    if answer is not None:
                        responses.append(answer)
                if not responses:
                    self._close_empty()
                    return
                body = responses if isinstance(payload, list) else responses[0]
                if self._wants_sse(payload):
                    self._send_sse(200, self._sse_body(body, payload))
                else:
                    self._send_json(200, body)

            def _close_empty(self) -> None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()

            # ------------------------------------------------------ messages

            def _handle_message(self, message: dict) -> dict | None:
                method = message.get("method")
                request_id = message.get("id")
                params = message.get("params") or {}
                if method in ("notifications/initialized", "notifications/cancelled"):
                    return None
                if method == "initialize":
                    result = {
                        "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {
                            "name": "foremka",
                            "title": "Foremka CAD",
                            "version": "1.0.0",
                        },
                        "instructions": fake.instructions,
                    }
                    return {"jsonrpc": "2.0", "id": request_id, "result": result}
                if method == "ping":
                    return {"jsonrpc": "2.0", "id": request_id, "result": {}}
                if method == "tools/list":
                    return {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {"tools": fake.tools_snapshot()},
                    }
                if method == "tools/call":
                    name = params.get("name", "")
                    arguments = params.get("arguments") or {}
                    result = fake.resolve(name, arguments)
                    if "__error__" in result:
                        error = result["__error__"]
                        return {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "error": {
                                "code": error.get("code", -32602),
                                "message": error.get("message", ""),
                            },
                        }
                    return {"jsonrpc": "2.0", "id": request_id, "result": result}
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"unknown method {method}"},
                }

            # ----------------------------------------------------------- SSE

            def _wants_sse(self, payload: Any) -> bool:
                if not fake.sse:
                    return False
                accept = self.headers.get("Accept", "")
                if "text/event-stream" not in accept:
                    return False
                messages = payload if isinstance(payload, list) else [payload]
                return any(
                    isinstance(message, dict) and message.get("method") == "tools/call"
                    for message in messages
                )

            def _sse_body(self, answer: dict, payload: Any) -> str:
                events = [": keepalive\n\n"]
                messages = payload if isinstance(payload, list) else [payload]
                for message in messages:
                    if not isinstance(message, dict):
                        continue
                    if message.get("method") != "tools/call":
                        continue
                    token = (message.get("params") or {}).get("_meta", {}).get("progressToken")
                    if token is None:
                        continue
                    progress = {
                        "jsonrpc": "2.0",
                        "method": "notifications/progress",
                        "params": {
                            "progressToken": token,
                            "progress": 1,
                            "total": 2,
                            "message": "still computing…",
                        },
                    }
                    events.append(f"event: message\ndata: {json.dumps(progress)}\n\n")
                events.append("event: message\ndata: " + json.dumps(answer, ensure_ascii=False) + "\n\n")
                return "".join(events)

        return Handler
