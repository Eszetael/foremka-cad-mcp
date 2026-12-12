"""Deterministic design checks and 3D-printer presets.

Only facts that come from ``measure`` and ``history`` are used.  There are no
wall-thickness or overhang heuristics: without the geometry kernel those would be
invented numbers.
"""

from __future__ import annotations

import math
from typing import Any

# Nominal build volumes in millimetres (x, y, z) with z as height.
PRINTERS: dict[str, tuple[float, float, float]] = {
    "bambu_x1c": (256.0, 256.0, 256.0),
    "bambu_p1s": (256.0, 256.0, 256.0),
    "bambu_a1": (256.0, 256.0, 256.0),
    "bambu_a1_mini": (180.0, 180.0, 180.0),
    "prusa_mk4": (250.0, 210.0, 220.0),
    "prusa_mini": (180.0, 180.0, 180.0),
    "ender3_v3": (220.0, 220.0, 250.0),
    "voron_350": (350.0, 350.0, 340.0),
}

DEFAULT_DENSITY = 1.24  # PLA, g/cm3
DEFAULT_FILAMENT = 1.75  # mm
FAILED_FLAGS = ("failed", "isError", "error", "rolledBack")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _bodies(measured: dict) -> list[dict]:
    bodies = measured.get("bodies")
    return [body for body in bodies if isinstance(body, dict)] if isinstance(bodies, list) else []


def _size(body: dict) -> tuple[float, float, float] | None:
    size = body.get("size")
    if not isinstance(size, list) or len(size) < 3:
        return None
    values = tuple(_number(value) for value in size[:3])
    if any(value is None for value in values):
        return None
    return values  # type: ignore[return-value]


def _total(measured: dict, key: str) -> float | None:
    total = 0.0
    found = False
    for body in _bodies(measured):
        value = _number(body.get(key))
        if value is not None:
            total += value
            found = True
    return total if found else None


def failed_operations(history: dict) -> list[dict]:
    operations = history.get("operations")
    if not isinstance(operations, list):
        return []
    failed: list[dict] = []
    for operation in operations:
        if not isinstance(operation, dict):
            continue
        if operation.get("ok") is False:
            failed.append(operation)
            continue
        if any(bool(operation.get(flag)) for flag in FAILED_FLAGS):
            failed.append(operation)
    return failed


def filament_estimate(
    volume_mm3: float, density_g_cm3: float, diameter_mm: float
) -> dict[str, float]:
    grams = volume_mm3 * density_g_cm3 / 1000.0
    area = math.pi * (diameter_mm / 2.0) ** 2
    metres = volume_mm3 / area / 1000.0
    return {"filament_g": round(grams, 2), "filament_m": round(metres, 2)}


def build_volume(
    rules: dict,
) -> tuple[float, float, float] | None:
    if isinstance(rules.get("build_volume_mm"), dict):
        volume = rules["build_volume_mm"]
        values = tuple(_number(volume.get(axis)) for axis in ("x", "y", "z"))
        if all(value is not None for value in values):
            return values  # type: ignore[return-value]
    printer = rules.get("printer")
    if isinstance(printer, str) and printer in PRINTERS:
        return PRINTERS[printer]
    return None


def _fits(
    body: dict, volume: tuple[float, float, float]
) -> tuple[bool, str]:
    size = _size(body)
    if size is None:
        return False, "bryła bez wymiarów"
    width, height, depth = size  # Foremka is Y-up: Y is the printer's Z
    box_x, box_y, box_z = volume
    if height > box_z:
        return False, f"wysokość {height:g} mm > {box_z:g} mm"
    candidates = [(width, depth), (depth, width)]
    for footprint_x, footprint_y in candidates:
        if footprint_x <= box_x and footprint_y <= box_y:
            return True, f"{footprint_x:g}×{footprint_y:g}×{height:g} mm mieści się"
    return False, f"podstawa {width:g}×{depth:g} mm > {box_x:g}×{box_y:g} mm"


def _check(rule: str, passed: bool, expected: Any, actual: Any, message: str) -> dict:
    return {
        "rule": rule,
        "passed": bool(passed),
        "expected": expected,
        "actual": actual,
        "message_pl": message,
    }


def evaluate_design(
    rules: dict,
    measured: dict,
    history: dict | None = None,
    interference: dict | None = None,
) -> dict:
    """Evaluate the deterministic rule set against ``measure``/``history`` results."""
    bodies = _bodies(measured)
    checks: list[dict] = []

    if isinstance(rules.get("bodies"), int) and not isinstance(rules.get("bodies"), bool):
        expected = int(rules["bodies"])
        checks.append(
            _check(
                "bodies",
                len(bodies) == expected,
                expected,
                len(bodies),
                f"oczekiwano {expected} brył, jest {len(bodies)}",
            )
        )

    if isinstance(rules.get("max_size_mm"), list):
        expected = [_number(value) for value in rules["max_size_mm"][:3]]
        valid = (
            len(expected) == 3
            and all(value is not None and value > 0 for value in expected)
            and all(value is not None and math.isfinite(value) for value in expected)
        )
        passed = valid and bool(bodies) and all(
            size is not None and all(a <= b for a, b in zip(size, expected))  # type: ignore[arg-type]
            for size in (_size(body) for body in bodies)
        )
        actual = [body.get("size") for body in bodies]
        checks.append(
            _check(
                "max_size_mm",
                passed,
                expected,
                actual,
                "wszystkie bryły mieszczą się w maksymalnych wymiarach"
                if passed
                else (
                    "nieprawidłowe wymiary w regule max_size_mm"
                    if not valid
                    else f"co najmniej jedna bryła przekracza oczekiwane [X, Y(wys.), Z] <= {expected}"
                ),
            )
        )

    if isinstance(rules.get("min_size_mm"), list):
        expected = [_number(value) for value in rules["min_size_mm"][:3]]
        valid = (
            len(expected) == 3
            and all(value is not None and value > 0 for value in expected)
            and all(value is not None and math.isfinite(value) for value in expected)
        )
        passed = valid and bool(bodies) and all(
            size is not None and all(a >= b for a, b in zip(size, expected))  # type: ignore[arg-type]
            for size in (_size(body) for body in bodies)
        )
        actual = [body.get("size") for body in bodies]
        checks.append(
            _check(
                "min_size_mm",
                passed,
                expected,
                actual,
                "wszystkie bryły są co najmniej tak duże jak wymagane"
                if passed
                else (
                    "nieprawidłowe wymiary w regule min_size_mm"
                    if not valid
                    else f"co najmniej jedna bryła jest mniejsza niż oczekiwane [X, Y(wys.), Z] >= {expected}"
                ),
            )
        )

    volume = build_volume(rules)
    if volume is not None:
        results = [(body.get("name"), _fits(body, volume)) for body in bodies]
        passed = bool(results) and all(ok for _, (ok, _) in results)
        failures = [f"{name}: {message}" for name, (ok, message) in results if not ok]
        checks.append(
            _check(
                "build_volume",
                passed,
                {"x": volume[0], "y": volume[1], "z": volume[2]},
                [
                    {"body": name, "fits": ok, "message_pl": message}
                    for name, (ok, message) in results
                ],
                "wszystkie bryły mieszczą się w polu roboczym drukarki"
                if passed
                else "; ".join(failures),
            )
        )

    total_volume = _total(measured, "volume")
    if isinstance(rules.get("volume_mm3"), dict):
        limits = rules["volume_mm3"]
        low = _number(limits.get("min"))
        high = _number(limits.get("max"))
        passed = total_volume is not None
        if low is not None and total_volume is not None:
            passed = passed and total_volume >= low
        if high is not None and total_volume is not None:
            passed = passed and total_volume <= high
        checks.append(
            _check(
                "volume_mm3",
                passed,
                {"min": low, "max": high},
                total_volume,
                "objętość w dozwolonym zakresie"
                if passed
                else f"objętość {total_volume} mm³ poza zakresem",
            )
        )

    total_mass = _total(measured, "mass")
    if isinstance(rules.get("mass_g"), dict):
        limits = rules["mass_g"]
        low = _number(limits.get("min"))
        high = _number(limits.get("max"))
        passed = total_mass is not None
        if low is not None and total_mass is not None:
            passed = passed and total_mass >= low
        if high is not None and total_mass is not None:
            passed = passed and total_mass <= high
        checks.append(
            _check(
                "mass_g",
                passed,
                {"min": low, "max": high},
                total_mass,
                "masa w dozwolonym zakresie"
                if passed
                else (
                    "brak masy — przypisz materiał w Foremce"
                    if total_mass is None
                    else f"masa {total_mass} g poza zakresem"
                ),
            )
        )

    if rules.get("no_interference") is True:
        if len(bodies) < 2:
            # Interference needs two bodies; a single (or empty) model is never overlapping.
            message = (
                "brak przenikania (pojedyncza bryła)"
                if len(bodies) == 1
                else "brak przenikania (brak brył)"
            )
            checks.append(_check("no_interference", True, "brak przenikania", [], message))
        else:
            pairs = _interference_pairs(interference or {})
            overlapping = [pair for pair in pairs if pair["overlap"]]
            checks.append(
                _check(
                    "no_interference",
                    bool(pairs) and not overlapping,
                    "brak przenikania",
                    pairs,
                    "bryły nie przenikają się"
                    if pairs and not overlapping
                    else (
                        "nie sprawdzono — brak wyniku interferencji"
                        if not pairs
                        else "przenikanie: " + ", ".join(f"{p['a']}↔{p['b']}" for p in overlapping)
                    ),
                )
            )

    if rules.get("no_failed_operations") is True:
        failed = failed_operations(history or {})
        checks.append(
            _check(
                "no_failed_operations",
                not failed,
                "brak nieudanych operacji",
                [operation.get("name") or operation.get("id") for operation in failed],
                "brak nieudanych operacji"
                if not failed
                else f"nieudane operacje: {len(failed)}",
            )
        )

    density = _number(rules.get("material_density_g_cm3")) or DEFAULT_DENSITY
    diameter = _number(rules.get("filament_diameter_mm")) or DEFAULT_FILAMENT
    estimates = (
        filament_estimate(total_volume, density, diameter)
        if total_volume is not None
        else {"filament_g": 0.0, "filament_m": 0.0}
    )
    return {
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
        "estimates": estimates,
        "bodies": len(bodies),
        "volume_mm3": total_volume,
        "mass_g": total_mass,
    }


def _interference_pairs(result: dict) -> list[dict]:
    raw = result.get("interference")
    pairs: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            a = item.get("a") or item.get("bodyA") or item.get("first") or item.get("pair", [None, None])[0]
            b = item.get("b") or item.get("bodyB") or item.get("second")
            if isinstance(item.get("pair"), list) and len(item["pair"]) >= 2:
                a, b = item["pair"][0], item["pair"][1]
            volume = _number(item.get("volume") or item.get("overlap_volume"))
            clearance = _number(item.get("clearance"))
            pieces = _number(item.get("pieces"))
            overlap = bool(item.get("overlap")) or (volume is not None and volume > 1e-9)
            if clearance is not None and clearance < 0:
                overlap = True
            if pieces is not None and pieces > 1:
                overlap = True
            pairs.append({"a": a, "b": b, "overlap": overlap, "volume": volume, "clearance": clearance})
    return pairs


def interference_args(measured: dict, limit: int = 20) -> list[str]:
    names = [str(body.get("name")) for body in _bodies(measured) if body.get("name")]
    return names[:limit]
