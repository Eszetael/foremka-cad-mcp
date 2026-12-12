from __future__ import annotations

import math

import pytest

from foremka_cad_mcp.checks import (
    PRINTERS,
    build_volume,
    evaluate_design,
    failed_operations,
    filament_estimate,
    interference_args,
)


def measured(bodies: list[dict]) -> dict:
    return {"bodies": bodies}


def body(name: str, size: list[float], volume: float = 1000.0, mass: float | None = None) -> dict:
    payload = {"name": name, "size": size, "volume": volume}
    if mass is not None:
        payload["mass"] = mass
    return payload


def test_filament_estimate_maths() -> None:
    estimate = filament_estimate(10_000.0, 1.24, 1.75)
    assert estimate["filament_g"] == 12.4
    assert estimate["filament_m"] == 4.16
    assert math.isclose(10_000 / (math.pi * (1.75 / 2) ** 2) / 1000, 4.157, rel_tol=1e-3)


def test_printer_presets() -> None:
    assert PRINTERS["prusa_mk4"] == (250.0, 210.0, 220.0)
    assert build_volume({"printer": "voron_350"}) == (350.0, 350.0, 340.0)
    assert build_volume({"build_volume_mm": {"x": 10, "y": 20, "z": 30}}) == (10.0, 20.0, 30.0)
    assert build_volume({}) is None


def test_bodies_rule() -> None:
    result = evaluate_design({"bodies": 2}, measured([body("a", [1, 1, 1]), body("b", [1, 1, 1])]))
    assert result["passed"] is True
    failed = evaluate_design({"bodies": 1}, measured([body("a", [1, 1, 1]), body("b", [1, 1, 1])]))
    assert failed["passed"] is False
    assert failed["checks"][0]["rule"] == "bodies"
    assert "oczekiwano 1" in failed["checks"][0]["message_pl"]


def test_size_rules() -> None:
    data = measured([body("a", [10, 4, 10])])
    assert evaluate_design({"max_size_mm": [12, 5, 12]}, data)["passed"] is True
    too_big = evaluate_design({"max_size_mm": [9, 5, 12]}, data)
    assert too_big["passed"] is False
    assert "[X, Y(wys.), Z] <=" in too_big["checks"][0]["message_pl"]
    assert evaluate_design({"min_size_mm": [9, 3, 9]}, data)["passed"] is True
    too_small = evaluate_design({"min_size_mm": [11, 3, 9]}, data)
    assert too_small["passed"] is False
    assert "[X, Y(wys.), Z] >=" in too_small["checks"][0]["message_pl"]


def test_build_volume_uses_y_as_height_and_rotates_footprint() -> None:
    data = measured([body("a", [200, 10, 100])])
    upright = evaluate_design({"build_volume_mm": {"x": 180, "y": 200, "z": 180}}, data)
    assert upright["passed"] is True  # rotated footprint 100x200 fits
    too_tall = evaluate_design({"build_volume_mm": {"x": 250, "y": 250, "z": 9}}, data)
    assert too_tall["passed"] is False
    assert "wysokość" in too_tall["checks"][0]["message_pl"]
    too_wide = evaluate_design({"printer": "bambu_a1_mini"}, measured([body("a", [200, 10, 200])]))
    assert too_wide["passed"] is False


def test_volume_and_mass_ranges() -> None:
    data = measured([body("a", [10, 4, 10], volume=50, mass=2)])
    assert evaluate_design({"volume_mm3": {"min": 40, "max": 60}}, data)["passed"] is True
    assert evaluate_design({"volume_mm3": {"min": 60}}, data)["passed"] is False
    assert evaluate_design({"mass_g": {"min": 1, "max": 3}}, data)["passed"] is True
    assert evaluate_design({"mass_g": {"min": 3}}, data)["passed"] is False


def test_mass_missing_fails_with_a_clear_message() -> None:
    result = evaluate_design({"mass_g": {"min": 1}}, measured([body("a", [1, 1, 1])]))
    assert result["passed"] is False
    assert "brak masy" in result["checks"][0]["message_pl"]


def test_interference_pairs() -> None:
    data = measured([body("a", [1, 1, 1]), body("b", [1, 1, 1])])
    clear = {"interference": [{"a": "a", "b": "b", "clearance": 2.0}]}
    assert evaluate_design({"no_interference": True}, data, interference=clear)["passed"] is True
    overlap = {"interference": [{"a": "a", "b": "b", "volume": 3.0}]}
    result = evaluate_design({"no_interference": True}, data, interference=overlap)
    assert result["passed"] is False
    assert "a↔b" in result["checks"][0]["message_pl"]


def test_single_body_has_no_interference() -> None:
    # The most common 3D-printing case must pass: one body cannot overlap itself.
    data = measured([body("a", [1, 1, 1])])
    result = evaluate_design({"no_interference": True}, data)
    assert result["passed"] is True
    assert result["checks"][0]["message_pl"] == "brak przenikania (pojedyncza bryła)"
    assert result["checks"][0]["actual"] == []


def test_no_bodies_has_no_interference() -> None:
    result = evaluate_design({"no_interference": True}, measured([]))
    assert result["passed"] is True
    assert result["checks"][0]["message_pl"] == "brak przenikania (brak brył)"


def test_two_bodies_without_interference_result_do_not_silently_pass() -> None:
    data = measured([body("a", [1, 1, 1]), body("b", [1, 1, 1])])
    result = evaluate_design({"no_interference": True}, data)
    assert result["passed"] is False
    assert "brak wyniku interferencji" in result["checks"][0]["message_pl"]


def test_failed_operations_keys() -> None:
    history = {
        "operations": [
            {"id": "op-1", "name": "Ok", "failed": False},
            {"id": "op-2", "name": "Zła", "failed": True},
            {"id": "op-3", "name": "Blad", "error": "boom"},
            {"id": "op-4", "name": "Wycofana", "rolledBack": "cofnięta"},
            {"id": "op-5", "name": "IsError", "isError": True},
            {"id": "op-6", "name": "OkFalse", "ok": False},
        ]
    }
    failed = failed_operations(history)
    assert {operation["id"] for operation in failed} == {"op-2", "op-3", "op-4", "op-5", "op-6"}


def test_no_failed_operations_rule() -> None:
    data = measured([body("a", [1, 1, 1])])
    clean = {"operations": [{"id": "op-1", "failed": False}]}
    assert evaluate_design({"no_failed_operations": True}, data, clean)["passed"] is True
    broken = {"operations": [{"id": "op-1", "failed": True}]}
    assert evaluate_design({"no_failed_operations": True}, data, broken)["passed"] is False


def test_estimates_use_total_volume() -> None:
    data = measured([body("a", [1, 1, 1], volume=5000), body("b", [1, 1, 1], volume=5000)])
    result = evaluate_design({}, data)
    assert result["volume_mm3"] == 10_000.0
    assert result["estimates"]["filament_g"] == 12.4


def test_interference_args_caps_at_20() -> None:
    data = measured([body(f"b{index}", [1, 1, 1]) for index in range(25)])
    assert len(interference_args(data)) == 20


@pytest.mark.parametrize(
    "value",
    [
        ["bad", 10, 10],
        [10, None, 10],
        [10, True, 10],
        [10, float("nan"), 10],
        [10, float("inf"), 10],
        [10, -5, 10],
        [10, 10],
    ],
)
def test_invalid_size_rules_do_not_crash(value: list) -> None:
    data = measured([body("a", [10, 4, 10])])
    for key in ("max_size_mm", "min_size_mm"):
        result = evaluate_design({key: value}, data)
        assert result["passed"] is False
        assert "nieprawidłowe" in result["checks"][0]["message_pl"]
