from __future__ import annotations

import json
import os
import tempfile
import zipfile
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from foremka_cad_mcp.config import Settings
from foremka_cad_mcp.server import build_server

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("FOREMKA_LIVE") != "1",
        reason="set FOREMKA_LIVE=1 to run against the real Foremka CAD GUI",
    ),
]

READ_TIMEOUT = timedelta(seconds=240)
CADQUERY = (
    "import cadquery as cq\n"
    'result = cq.Workplane("XY").box(60, 40, 8)'
    '.edges("|Z").fillet(3).faces(">Z").workplane().hole(10)'
)


@asynccontextmanager
async def live_session():
    with tempfile.TemporaryDirectory(prefix="foremka-live-") as tmp:
        env = dict(os.environ)
        # Live tests must not overwrite the user's real catalogue cache or checkpoints.
        env["FOREMKA_CACHE_DIR"] = str(Path(tmp) / "cache")
        env["FOREMKA_CHECKPOINT_DIR"] = str(Path(tmp) / "checkpoints")
        settings = Settings.from_env(env)
        server = build_server(settings)
        ctx = server.app_context  # type: ignore[attr-defined]
        try:
            async with create_connected_server_and_client_session(server) as client:
                yield client, ctx, settings
        finally:
            await ctx.upstream.aclose()


async def call(client, name: str, arguments: dict):
    return await client.call_tool(name, arguments, read_timeout_seconds=READ_TIMEOUT)


def payload(result, *, allow_error: bool = False) -> dict:
    text = result.content[0].text if result.content else "{}"
    try:
        data = json.loads(text)
    except ValueError:
        data = {"raw": text}
    if not allow_error:
        assert not result.isError, data
    return data


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def test_live_end_to_end(tmp_path: Path) -> None:
    async with live_session() as (client, _ctx, _settings):
        launched = False
        pid: int | None = None
        try:
            # 1. Launch (or reuse a running instance).
            launch = payload(await call(client, "foremka_launch", {"wait": True, "timeout_s": 120}))
            assert launch["ready"] is True, launch
            launched = bool(launch["launched"])
            pid = launch.get("pid")
            if launch["already_running"]:
                status = payload(await call(client, "status", {}), allow_error=True)
                if status.get("unsavedChanges"):
                    pytest.skip(
                        "Foremka is already running with unsaved changes; refusing to disturb the user's session"
                    )

            # 2. Only clear the document when this test started Foremka, and never pass
            # discard: true: upstream then opens an interactive confirmation dialog that a
            # headless run cannot answer. A freshly launched instance is empty anyway.
            if launched:
                before = payload(await call(client, "status", {}))
                assert not before.get("unsavedChanges"), before
                opened = payload(await call(client, "open_project", {"new": True}))
                assert opened.get("ok") is not False, opened

            # 3. Build the plate.
            script = payload(await call(client, "run_script", {"source": CADQUERY}))
            assert script.get("ok") is not False, script

            # 4. Measure it.
            measured = payload(await call(client, "measure", {}))
            bodies = measured.get("bodies") or []
            assert len(bodies) == 1, measured
            body = bodies[0]
            assert [round(value, 3) for value in body["size"]] == [60.0, 8.0, 40.0], body
            assert abs(float(body["volume"]) - 18509.88) <= 0.5, body

            # 5. Six-view sheet with a PNG.
            views = await call(client, "views", {})
            assert not views.isError
            images = [item for item in views.content if getattr(item, "type", "") == "image"]
            assert images, "views returned no image"
            assert images[0].mimeType == "image/png"

            # 6. Export every format save_project supports.
            exports = {
                "p.step": None,
                "p.stl": None,
                "p.3mf": None,
                "p.fmk": None,
            }
            for name in exports:
                path = tmp_path / name
                saved = payload(await call(client, "save_project", {"path": str(path), "overwrite": True}))
                assert saved.get("ok") is not False, saved
                assert path.is_file(), f"{path} was not written"
                assert path.stat().st_size > 1024, f"{path} is too small"
            assert (
                (tmp_path / "p.step")
                .read_text(encoding="utf-8", errors="replace")
                .startswith("ISO-10303-21;")
            )
            for name in ("p.3mf", "p.fmk"):
                assert zipfile.is_zipfile(tmp_path / name), f"{name} is not a zip archive"

            # 7. Offline .fmk inspection.
            inspection = payload(await call(client, "foremka_inspect_fmk", {"path": str(tmp_path / "p.fmk")}))
            assert inspection["integrity"]["ok"] is True, inspection["integrity"]
            assert inspection["counts"]["features"] == 3, inspection

            # ---------------------------------------------------------- v2 flows
            from foremka_cad_mcp.checks import failed_operations
            from foremka_cad_mcp.fmk import load_manifest

            # 8. Checkpoint the current document.
            before = payload(await call(client, "foremka_checkpoint", {"label": "przed-v2"}))
            assert Path(before["path"]).is_file(), before

            # 10. Build a native parametric model (verifies state.parameters shape later).
            native = "w = param(\"w\", 20)\nresult = box([w, 10, 10])"
            ran = payload(await call(client, "run_script", {"source": native}))
            assert ran.get("ok") is not False, ran
            measured_after = payload(await call(client, "measure", {}))
            assert len(measured_after["bodies"]) >= 2, measured_after

            # 11. Checkpoint again and verify the three v2 assumptions from the archive.
            checkpoint = payload(await call(client, "foremka_checkpoint", {"label": "po-param"}))
            manifest = load_manifest(checkpoint["path"])
            state = manifest["document"]["state"]
            parameters = state.get("parameters") or []
            parameter_entries = [
                {"name": item.get("name"), "expression": item.get("expression")}
                for item in parameters
                if isinstance(item, dict)
            ]
            assert any(
                entry["name"] == "w" and entry["expression"] == "20" for entry in parameter_entries
            ), parameter_entries
            body_meshes = state.get("bodyMeshes") or {}
            assert body_meshes, state.keys()
            first_body = min(body_meshes)
            reference = body_meshes[first_body]
            assert isinstance(reference, dict), reference
            assert any(
                isinstance(value, (dict, int)) for value in reference.values()
            ), reference

            mesh_out = tmp_path / "checkpoint.stl"
            mesh = payload(
                await call(
                    client,
                    "foremka_fmk_extract_mesh",
                    {
                        "path": checkpoint["path"],
                        "out": str(mesh_out),
                        "body": first_body,
                        "keep_y_up": True,
                    },
                )
            )
            assert mesh["triangles"] > 0, mesh
            assert mesh_out.stat().st_size > 84, mesh

            # 12. Variant family: different sizes, parameters restored in finally.
            variants = payload(
                await call(
                    client,
                    "foremka_export_variants",
                    {
                        "matrix": {"w": ["20", "30"]},
                        "out_dir": str(tmp_path / "variants"),
                        "formats": ["step"],
                    },
                )
            )
            assert variants["restored"] is True, variants
            assert len(variants["variants"]) == 2, variants
            assert all(item["ok"] for item in variants["variants"]), variants["variants"]
            sizes = [
                [round(float(item["size"][0]), 3) for item in variant["bodies"]]
                for variant in variants["variants"]
            ]
            assert sizes[0] != sizes[1], sizes
            # Verify the restore from a fresh checkpoint: status may not expose parameters.
            after_variants = payload(
                await call(client, "foremka_checkpoint", {"label": "po-wariantach"})
            )
            after_state = load_manifest(after_variants["path"])["document"]["state"]
            after_parameters = {
                item.get("name"): item.get("expression")
                for item in (after_state.get("parameters") or [])
                if isinstance(item, dict)
            }
            assert after_parameters.get("w") == "20", after_parameters

            # 13. History failure flag: successful project has no failed operations and the
            # observed keys are recorded for the report.
            history = payload(await call(client, "history", {"action": "list"}))
            assert failed_operations(history) == [], history.get("operations")
            observed = {
                "parameters": parameter_entries,
                "history_keys": sorted(
                    {key for item in history.get("operations", []) if isinstance(item, dict) for key in item}
                ),
                "body_meshes": {
                    key: reference for key, reference in sorted(body_meshes.items())[:2]
                },
            }
            print("LIVE_ASSUMPTIONS " + json.dumps(observed, ensure_ascii=False))

            # 14. Release pack and design checks.
            pack = payload(
                await call(
                    client,
                    "foremka_release_pack",
                    {
                        "out_dir": str(tmp_path / "pack"),
                        "name": "test-live",
                        "formats": ["step", "3mf", "stl"],
                        "include_fmk": True,
                        "include_views": True,
                    },
                )
            )
            for item in pack["files"]:
                assert (tmp_path / "pack" / item["name"]).is_file(), item
            report = (tmp_path / "pack" / "raport.md").read_text(encoding="utf-8")
            assert "# Paczka wydawnicza" in report
            design = payload(
                await call(
                    client,
                    "foremka_check_design",
                    {"rules": {"printer": "prusa_mk4", "no_failed_operations": True}},
                )
            )
            assert design["passed"] is True, design["checks"]
        finally:
            # Always clean up, even when the launch itself failed before `launched`
            # was known (e.g. the MCP port was busy and the app never connected).
            shutdown = payload(
                await call(client, "foremka_shutdown", {"force": True}), allow_error=True
            )
            if launched:
                assert shutdown.get("ok") is True, shutdown
                if pid is not None:
                    assert pid_alive(pid) is False, f"pid {pid} is still running"


async def _stop_if_owned(client) -> None:
    connection = payload(await call(client, "foremka_connection", {}), allow_error=True)
    if not connection.get("backend_listening"):
        return
    if connection.get("started_by_this_server"):
        shutdown = payload(await call(client, "foremka_shutdown", {"force": True}), allow_error=True)
        assert shutdown.get("ok") is True, shutdown


async def test_live_launch_with_file(tmp_path: Path) -> None:
    """Verify opening files by launching Foremka with them (0.4.35 queues forwarded files)."""
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "plate.step"
    assert fixture.is_file(), fixture
    async with live_session() as (client, _ctx, _settings):
        connection = payload(await call(client, "foremka_connection", {}), allow_error=True)
        if connection.get("backend_listening"):
            pytest.skip("Foremka is already running; launch-with-file needs a fresh process")
        pids: list[int] = []
        try:
            # 1. Launch with a STEP file: the insert panel appears at startup.
            imported = payload(
                await call(client, "foremka_launch", {"file": str(fixture), "timeout_s": 120})
            )
            assert imported["launched"] is True, imported
            pids.append(imported["pid"])
            assert imported["ready"] is True, imported
            assert imported["opened"]["kind"] == "import", imported["opened"]
            bodies = imported["opened"]["bodies"]
            assert len(bodies) == 1, bodies
            assert [round(value, 3) for value in bodies[0]["size"]] == [10.0, 10.0, 10.0], bodies

            # 2. Checkpoint, then relaunch with the .fmk (startup argument path).
            checkpoint = payload(await call(client, "foremka_checkpoint", {"label": "live-file"}))
            await _stop_if_owned(client)

            opened = payload(
                await call(
                    client,
                    "foremka_launch",
                    {"file": checkpoint["path"], "timeout_s": 120},
                )
            )
            assert opened["launched"] is True, opened
            pids.append(opened["pid"])
            assert opened["opened"]["kind"] == "project", opened["opened"]
            assert opened["opened"]["project"] == Path(checkpoint["path"]).stem, opened["opened"]
            assert len(opened["opened"]["bodies"]) == 1, opened["opened"]
        finally:
            await _stop_if_owned(client)
            for pid in pids:
                assert pid_alive(pid) is False, f"pid {pid} is still running"
