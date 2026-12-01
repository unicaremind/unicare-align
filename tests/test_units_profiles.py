"""standardize_vitals: unicareos-units-v1 (UniCareOS record path, gaps included) and units-v2."""

from __future__ import annotations

from copy import deepcopy
import math

import pytest

from unicare_align import UNITS_PROFILES, VitalsResult, standardize_vitals

V1, V2 = "unicareos-units-v1", "units-v2"
ALL = {"temperature": 98.6, "temperature_unit": "F", "weight": "160", "weight_unit": "lbs",
       "height": 70, "height_unit": "in", "lab_results": [{"analyte": "creatinine", "value": 1, "unit": "mg/dl"}],
       "source": "kept"}


def test_profiles_are_declared_and_v1_is_the_default():
    assert UNITS_PROFILES == (V1, V2)
    assert standardize_vitals(ALL) == standardize_vitals(ALL, profile=V1)
    with pytest.raises(ValueError, match="unsupported units profile"):
        standardize_vitals(ALL, profile="units-v3")


@pytest.mark.parametrize("profile", [V1, V2])
def test_converts_vitals_and_leaves_everything_else(profile):
    before = deepcopy(ALL)
    result = standardize_vitals(ALL, profile=profile)
    assert isinstance(result, VitalsResult)
    assert ALL == before, "input must not be mutated"
    record = result.record
    assert record["temperature"] == pytest.approx(37.0) and record["temperature_unit"] == "celsius"
    assert record["weight"] == pytest.approx(72.57472) and record["weight_unit"] == "kg"
    assert record["height"] == pytest.approx(177.8) and record["height_unit"] == "cm"
    assert record["lab_results"] == ALL["lab_results"] and record["source"] == "kept"
    assert result.conversions == {"temperature": 1, "weight": 1, "height": 1}
    assert result.issues == ()


@pytest.mark.parametrize("profile", [V1, V2])
@pytest.mark.parametrize("record", [
    {"temperature": 37, "temperature_unit": "c"},
    {"temperature": 37, "temperature_unit": "K"},
    {"weight": 70, "weight_unit": "kg"},
    {"height": 170},
    {"height_unit": "in"},
])
def test_canonical_unknown_or_incomplete_vitals_are_unchanged(profile, record):
    result = standardize_vitals(record, profile=profile)
    assert result.record == record and result.conversions == {} and result.issues == ()


# --- unicareos-units-v1: the host record path, reproduced on purpose -----------------

def test_v1_does_not_trim_the_unit():
    record = {"temperature": 98.6, "temperature_unit": " F ", "weight": 10, "weight_unit": "LBS "}
    assert standardize_vitals(record, profile=V1) == VitalsResult(record=record, conversions={})


@pytest.mark.parametrize("value,error", [(None, TypeError), ("bad", ValueError), ([], TypeError)])
def test_v1_raises_like_the_host_for_unusable_values_even_with_an_unknown_unit(value, error):
    with pytest.raises(error):
        standardize_vitals({"weight": value, "weight_unit": "?"}, profile=V1)


def test_v1_stops_at_the_first_unusable_vital_in_host_order():
    with pytest.raises(TypeError):
        standardize_vitals({"temperature": None, "temperature_unit": "f", "weight": 1, "weight_unit": "lb"},
                           profile=V1)


def test_v1_converts_booleans_and_nonfinite_values():
    result = standardize_vitals({"weight": True, "weight_unit": "lb", "height": "Infinity", "height_unit": "in",
                                 "temperature": "NaN", "temperature_unit": "f"}, profile=V1)
    assert result.record["weight"] == pytest.approx(0.453592)
    assert result.record["height"] == math.inf
    assert math.isnan(result.record["temperature"])
    assert result.conversions == {"temperature": 1, "weight": 1, "height": 1}


# --- units-v2: corrected -------------------------------------------------------------

@pytest.mark.parametrize("unit", [" F ", "f ", " Fahrenheit"])
def test_v2_trims_the_unit_like_the_scalar_helpers(unit):
    result = standardize_vitals({"temperature": 98.6, "temperature_unit": unit}, profile=V2)
    assert result.record == {"temperature": pytest.approx(37.0), "temperature_unit": "celsius"}
    assert result.conversions == {"temperature": 1}


@pytest.mark.parametrize("value,issue", [
    (None, "null"), ("bad", "non_numeric"), ("", "non_numeric"), (True, "non_numeric"), ([], "non_numeric"),
    ("NaN", "nonfinite"), ("Infinity", "nonfinite"), ("-inf", "nonfinite"), (math.nan, "nonfinite"),
    ("1e309", "nonfinite"),
])
def test_v2_reports_unusable_values_and_leaves_them_unchanged(value, issue):
    record = {"weight": value, "weight_unit": " lbs ", "height": 70, "height_unit": "in"}
    result = standardize_vitals(record, profile=V2)
    assert result.record["weight"] is value and result.record["weight_unit"] == " lbs "
    assert result.record["height"] == pytest.approx(177.8)
    assert result.conversions == {"height": 1}
    assert result.issues == ({"field": "weight", "issue": issue},)


def test_v2_numeric_strings_are_values():
    result = standardize_vitals({"height": " 5 ", "height_unit": "ft"}, profile=V2)
    assert result.record["height"] == pytest.approx(152.4) and result.issues == ()
