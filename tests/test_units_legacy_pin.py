"""Pin standardize_vitals profile unicareos-units-v1 to the removed UniCareOS vital path.

The corpus is the 435-case set of UniCareOS scripts/verify_data_engine_units.py plus the
2,000 seeded records (seed 20261110) of scripts/verify_data_engine_units_profiles.py,
with laboratory results removed (they stay host-side). verify_data_engine_units_profiles
found zero mismatches between this profile and UnitMapper.convert_record; on
2026-11-10 the digest of their vital outcomes on this corpus was computed from the
host and from this module (identical) and the host switched to units-v2.
"""

from __future__ import annotations

from hashlib import sha256
import json
import random

from unicare_align import standardize_vitals

SEED = 20261110
RANDOM_CASES = 2000
# Computed from UnitMapper.convert_record and from this profile on 2026-11-10 (identical).
PINNED_OUTCOME_DIGEST = "48203f5e2190af184624536630905c73b7da2a7ea547dfcd43e0a128a6f0bc9c"

def cases():
    for field, unit_field, units in (
        ("temperature", "temperature_unit", ("f", "fahrenheit", "c", "celsius", "K", "?")),
        ("weight", "weight_unit", ("lb", "lbs", "pounds", "kg", "oz", "?")),
        ("height", "height_unit", ("in", "inches", "ft", "feet", "cm", "?")),
    ):
        for unit in (*units, *(" " + unit.upper() + " " for unit in units)):
            for value in (-1, 0, 1, 37, 98.6, 9999, "5", "bad", None, False, "NaN", "Infinity"):
                yield {field: value, unit_field: unit}
    yield {"lab_results": [{"analyte": "creatinine", "value": 1, "unit": "mg/dl"}]}
    yield {"lab_results": [{"analyte": "glucose", "value": "bad", "unit": "mg/dl"}]}
    yield {"weight": 160, "weight_unit": "lbs", "temperature": 98.6,
           "temperature_unit": "fahrenheit", "height": 70, "height_unit": "in"}


VITALS = (("temperature", "temperature_unit"), ("weight", "weight_unit"), ("height", "height_unit"))
UNITS = {"temperature": ("f", "F", "fahrenheit", "c", "celsius", "K", "?"),
         "weight": ("lb", "lbs", "Pounds", "kg", "oz", "?"),
         "height": ("in", "inches", "ft", "FEET", "cm", "?")}
VALUES = (-1, 0, 1, 37, 98.6, 160, 70, 9999, "5", " 6.5 ", "bad", "", None, True, False, "NaN", "Infinity",
          "-inf", "1e309", float("nan"), float("inf"), [], {})


def random_cases(rng: random.Random):
    for _ in range(RANDOM_CASES):
        record = {}
        for field, unit_field in VITALS:
            if rng.random() < 0.7:
                record[field] = rng.choice(VALUES)
            if rng.random() < 0.8:
                unit = rng.choice(UNITS[field])
                record[unit_field] = rng.choice((unit, f" {unit}", f"{unit} ", f" {unit.upper()} ", unit.upper()))
        if rng.random() < 0.2:
            record["lab_results"] = [{"analyte": rng.choice(("creatinine", "glucose", "unknown")),
                                      "value": rng.choice((1, 5.5, "bad")), "unit": rng.choice(("mg/dl", "umol/l"))}]
        record["note"] = "kept"
        yield record


def align_vitals(record):
    result = standardize_vitals(record, profile="unicareos-units-v1")
    return result.record, result.conversions


def _call(fn, *args):
    try:
        return ["ok", list(fn(*args))]
    except Exception as exc:  # noqa: BLE001 — exception types were compared too
        return ["raise", type(exc).__name__]


def corpus():
    records = list(cases()) + list(random_cases(random.Random(SEED)))
    return [{k: v for k, v in record.items() if k != "lab_results"} for record in records]


def outcome_digest(vitals=align_vitals) -> tuple[int, str]:
    records = corpus()
    outcomes = [_call(vitals, record) for record in records]
    payload = json.dumps(outcomes, sort_keys=True, ensure_ascii=True, default=str)
    return len(records), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_legacy_equivalent():
    count, digest = outcome_digest()
    assert count == 2435
    assert digest == PINNED_OUTCOME_DIGEST
