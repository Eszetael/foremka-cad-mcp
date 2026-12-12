from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "smoke_stdio.py"
REAL_CACHE = Path.home() / ".cache" / "foremka-cad-mcp"


def _cache_snapshot() -> dict[str, bytes]:
    if not REAL_CACHE.is_dir():
        return {}
    return {path.name: path.read_bytes() for path in REAL_CACHE.glob("catalog-*.json")}


def test_smoke_stdio_against_fake_does_not_touch_the_real_cache() -> None:
    before = _cache_snapshot()
    process = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert process.returncode == 0, process.stderr[-3000:]
    assert "OK: initialize" in process.stderr
    assert "non-JSON stdout line" not in process.stderr
    assert "leaked" not in process.stderr
    # smoke_stdio.py must use a temporary cache/checkpoint dir, never the user's.
    assert _cache_snapshot() == before
