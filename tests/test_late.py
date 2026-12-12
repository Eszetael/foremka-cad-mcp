from __future__ import annotations

from foremka_cad_mcp.late import LateResultMailbox


def entry(call: str, *, result: dict | None = None, seconds: float = 1.0, lost: bool = False) -> dict:
    return {
        "tool": "run_script",
        "call": call,
        "seconds": seconds,
        "result": result or {"content": [{"type": "text", "text": '{"ok": true}'}]},
        "isError": False,
        "lost": lost,
    }


def test_absorb_and_get() -> None:
    mailbox = LateResultMailbox()
    stored = mailbox.absorb({"finishedLate": [entry("c1"), entry("c2", lost=True)]})

    assert stored == ["c1", "c2"]
    assert len(mailbox) == 2
    first = mailbox.get("c1")
    assert first is not None
    assert first.tool == "run_script"
    assert first.seconds == 1.0
    assert first.lost is False
    second = mailbox.get("c2")
    assert second is not None and second.lost is True


def test_ignores_malformed_entries() -> None:
    mailbox = LateResultMailbox()
    stored = mailbox.absorb({"finishedLate": [None, 3, {}, {"call": 5}, {"call": ""}]})
    assert stored == []
    assert len(mailbox) == 0


def test_status_without_finished_late() -> None:
    mailbox = LateResultMailbox()
    assert mailbox.absorb({"connected": True}) == []


def test_expiry() -> None:
    mailbox = LateResultMailbox(ttl_s=0.01)
    mailbox.absorb({"finishedLate": [entry("c1")]})
    assert mailbox.get("c1") is not None
    import time

    time.sleep(0.02)
    assert mailbox.get("c1") is None
    assert len(mailbox) == 0


def test_max_entries_keeps_newest() -> None:
    mailbox = LateResultMailbox(max_entries=3)
    mailbox.absorb({"finishedLate": [entry(f"c{index}") for index in range(5)]})
    assert len(mailbox) == 3
    assert mailbox.get("c0") is None
    assert mailbox.get("c4") is not None


def test_reabsorb_updates_throttle_order() -> None:
    mailbox = LateResultMailbox()
    mailbox.absorb({"finishedLate": [entry("c1", seconds=1)]})
    mailbox.absorb({"finishedLate": [entry("c1", seconds=2)]})
    assert len(mailbox) == 1
    stored = mailbox.get("c1")
    assert stored is not None and stored.seconds == 2.0


def test_entries_are_copied() -> None:
    mailbox = LateResultMailbox()
    item = entry("c1")
    mailbox.absorb({"finishedLate": [item]})
    item["result"]["content"][0]["text"] = "mutated"
    stored = mailbox.get("c1")
    assert stored is not None
    assert stored.result["content"][0]["text"] != "mutated"
