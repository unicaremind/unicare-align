"""Pure unit conversions that do not require terminology or clinical tables."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping

UNITS_PROFILES = ("unicareos-units-v1", "units-v2")
UNITS_RULES_VERSION = {
    "unicareos-units-v1": "units-legacy-0.1.0",
    "units-v2": "units-0.2.0",
}


def convert_temperature(value: float, from_unit: str, to_unit: str = "celsius") -> float:
    source, target = from_unit.lower().strip(), to_unit.lower().strip()
    if source == target or (source in {"c", "celsius"} and target == "celsius"):
        return value
    if source in {"f", "fahrenheit"} and target in {"c", "celsius"}:
        return (value - 32) * 5 / 9
    if source in {"c", "celsius"} and target in {"f", "fahrenheit"}:
        return value * 9 / 5 + 32
    return value


def convert_weight(value: float, from_unit: str, to_unit: str = "kg") -> float:
    source, target = from_unit.lower().strip(), to_unit.lower().strip()
    if source == target:
        return value
    if source in {"lb", "lbs", "pounds"} and target == "kg":
        return value * 0.453592
    if source == "kg" and target in {"lb", "lbs", "pounds"}:
        return value / 0.453592
    if source in {"oz", "ounces"} and target == "g":
        return value * 28.3495
    if source == "g" and target in {"oz", "ounces"}:
        return value / 28.3495
    return value


def convert_volume(value: float, from_unit: str, to_unit: str = "ml") -> float:
    """Legacy host volume factors; this does not perform dosing validation."""
    source, target = from_unit.lower().strip(), to_unit.lower().strip()
    if source == target:
        return value
    if source in {"oz", "fl oz"} and target == "ml":
        return value * 29.5735
    if source == "ml" and target in {"oz", "fl oz"}:
        return value / 29.5735
    if source in {"cup", "cups"} and target == "ml":
        return value * 236.588
    if source == "ml" and target in {"cup", "cups"}:
        return value / 236.588
    return value


def convert_height(value: float, from_unit: str, to_unit: str = "cm") -> float:
    source, target = from_unit.lower().strip(), to_unit.lower().strip()
    if source == target:
        return value
    if source in {"in", "inches"} and target == "cm":
        return value * 2.54
    if source in {"ft", "feet"} and target == "cm":
        return value * 30.48
    if source == "cm" and target in {"in", "inches"}:
        return value / 2.54
    if source == "cm" and target in {"ft", "feet"}:
        return value / 30.48
    return value


def standardize_units(record: Mapping[str, Any]) -> dict[str, Any]:
    """Convert temperature, weight and height fields to canonical units.

    Unknown or non-numeric values are preserved. Clinical plausibility checks
    and laboratory analyte tables remain host-side responsibilities.
    """
    converted = dict(record)
    converters = {
        "temperature": ("temperature_unit", convert_temperature, "celsius", {"f", "fahrenheit"}),
        "weight": ("weight_unit", convert_weight, "kg", {"lb", "lbs", "pounds"}),
        "height": ("height_unit", convert_height, "cm", {"in", "inches", "ft", "feet"}),
    }
    for field, (unit_field, converter, target, sources) in converters.items():
        if field not in record or unit_field not in record:
            continue
        try:
            value = float(record[field])
        except (TypeError, ValueError):
            continue
        source = str(record[unit_field]).lower().strip()
        if source in sources:
            converted[field] = converter(value, source, target)
            converted[unit_field] = target
    return converted



# --- Profiled vital-sign record conversion -------------------------------------------

# (value field, unit field, converter, canonical unit, source units), in host order.
_VITALS = (
    ("temperature", "temperature_unit", convert_temperature, "celsius", ("fahrenheit", "f")),
    ("weight", "weight_unit", convert_weight, "kg", ("lb", "lbs", "pounds")),
    ("height", "height_unit", convert_height, "cm", ("in", "inches", "ft", "feet")),
)


@dataclass(frozen=True)
class VitalsResult:
    """``record``: a shallow copy with converted vitals. ``conversions``: ``{field: 1}``
    per converted vital. ``issues`` (``units-v2`` only): one entry per vital that was
    left unchanged because its value is unusable, ``{"field", "issue"}`` with issue
    ``null``, ``non_numeric`` or ``nonfinite``. The caller decides what an issue means
    (a quality flag, a rejection); the engine never reports it as converted."""

    record: dict[str, Any]
    conversions: dict[str, int]
    issues: tuple[dict[str, str], ...] = ()


def standardize_vitals(record: Mapping[str, Any], *, profile: str = "unicareos-units-v1") -> VitalsResult:
    """Convert temperature, weight and height to celsius, kg and cm.

    A vital is considered when both its value and unit fields are present.
    Laboratory results, plausibility ranges and quality flags are host-owned and
    untouched here. ``unicareos-units-v1`` reproduces the UniCareOS record path,
    including its gaps; ``units-v2`` corrects them (see docs/UNIT_CONVERSIONS.md).
    """
    if profile not in UNITS_PROFILES:
        raise ValueError("unsupported units profile")
    converted = dict(record)
    conversions: dict[str, int] = {}
    issues: list[dict[str, str]] = []
    for field, unit_field, converter, target, sources in _VITALS:
        if field not in record or unit_field not in record:
            continue
        raw = record[field]
        if profile == "unicareos-units-v1":
            value = float(raw)  # TypeError / ValueError propagate, as in the host
            unit = str(record[unit_field])
            matched = unit.lower() in sources  # not trimmed: " F " is left as is
        else:
            issue = _value_issue(raw)
            if issue:
                issues.append({"field": field, "issue": issue})
                continue
            value = float(raw)
            unit = str(record[unit_field]).lower().strip()
            matched = unit in sources
        if matched:
            converted[field] = converter(value, unit, target)
            converted[unit_field] = target
            conversions[field] = 1
    return VitalsResult(record=converted, conversions=conversions, issues=tuple(issues))


def _value_issue(raw: Any) -> str | None:
    if raw is None:
        return "null"
    if isinstance(raw, bool):
        return "non_numeric"
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return "non_numeric"
    return None if math.isfinite(value) else "nonfinite"
