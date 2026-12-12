"""Late-result mailbox for Foremka's ``stillRunning`` calls.

The upstream backend keeps finished late results in ``status.finishedLate`` and
**removes** them when a client reads them.  Every client of the local server
shares owner ``"local"``, so a naive poller could steal a result from the
agent's own ``status`` call or from another MCP client.  The proxy therefore
copies every ``finishedLate`` entry it sees into this mailbox and serves the
copy to the waiting call; the upstream result still reaches the original reader
unchanged.
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass
from typing import Any

TTL_S = 3600.0
MAX_ENTRIES = 50


@dataclass
class LateEntry:
    call: str
    tool: str | None
    seconds: float | None
    result: dict
    is_error: bool
    lost: bool
    stored_at: float


class LateResultMailbox:
    def __init__(self, *, ttl_s: float = TTL_S, max_entries: int = MAX_ENTRIES) -> None:
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self._entries: dict[str, LateEntry] = {}
        self._order: list[str] = []

    def __len__(self) -> int:
        self._expire()
        return len(self._entries)

    def absorb(self, status_json: dict) -> list[str]:
        """Copy every ``finishedLate`` entry; return the call ids absorbed."""
        late = status_json.get("finishedLate")
        if not isinstance(late, list):
            return []
        absorbed: list[str] = []
        now = time.monotonic()
        for item in late:
            if not isinstance(item, dict):
                continue
            call = item.get("call")
            if not isinstance(call, str) or not call:
                continue
            result = item.get("result")
            entry = LateEntry(
                call=call,
                tool=item.get("tool") if isinstance(item.get("tool"), str) else None,
                seconds=float(item["seconds"]) if isinstance(item.get("seconds"), (int, float)) else None,
                result=copy.deepcopy(result) if isinstance(result, dict) else {},
                is_error=bool(item.get("isError")),
                lost=bool(item.get("lost")),
                stored_at=now,
            )
            self._entries[call] = entry
            self._order = [existing for existing in self._order if existing != call]
            self._order.append(call)
            absorbed.append(call)
        self._expire(now)
        self._trim()
        return absorbed

    def get(self, call: str) -> LateEntry | None:
        self._expire()
        return self._entries.get(call)

    def clear(self) -> None:
        self._entries.clear()
        self._order.clear()

    def _expire(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        expired = [
            call for call, entry in self._entries.items() if now - entry.stored_at > self.ttl_s
        ]
        for call in expired:
            self._entries.pop(call, None)
            self._order = [existing for existing in self._order if existing != call]

    def _trim(self) -> None:
        while len(self._order) > self.max_entries:
            oldest = self._order.pop(0)
            self._entries.pop(oldest, None)

    def as_dict(self) -> dict[str, Any]:  # pragma: no cover - diagnostics only
        self._expire()
        return {
            call: {
                "tool": entry.tool,
                "seconds": entry.seconds,
                "isError": entry.is_error,
                "lost": entry.lost,
            }
            for call, entry in self._entries.items()
        }
