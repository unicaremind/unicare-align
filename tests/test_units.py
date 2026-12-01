from unicare_align import standardize_units


def test_pure_unit_conversions_match_canonical_units():
    result = standardize_units({
        "temperature": 98.6, "temperature_unit": "F",
        "weight": 10, "weight_unit": "lbs",
        "height": 10, "height_unit": "inches",
        "source": "kept",
    })
    assert round(result["temperature"], 4) == 37.0
    assert result["temperature_unit"] == "celsius"
    assert round(result["weight"], 6) == 4.53592
    assert result["weight_unit"] == "kg"
    assert result["height"] == 25.4
    assert result["height_unit"] == "cm"
    assert result["source"] == "kept"


def test_unknown_and_non_numeric_units_are_preserved():
    record = {"weight": "unknown", "weight_unit": "lbs", "lab_results": []}
    assert standardize_units(record) == record



import pytest
from unicare_align import convert_volume, convert_weight


@pytest.mark.parametrize("unit", ["oz", "ounces", " OZ "])
def test_ounce_gram_conversion_and_inverse(unit):
    assert convert_weight(2, unit, "g") == pytest.approx(56.699)
    assert convert_weight(56.699, "g", unit) == pytest.approx(2)


@pytest.mark.parametrize("unit,expected", [
    ("oz", 29.5735), ("fl oz", 29.5735), (" FL OZ ", 29.5735),
    ("cup", 236.588), ("cups", 236.588),
])
def test_volume_conversion_and_inverse(unit, expected):
    assert convert_volume(1, unit) == expected
    assert convert_volume(expected, "ml", unit) == pytest.approx(1)


def test_scalar_extensions_do_not_change_batch_records():
    assert convert_volume(7, "unknown") == 7
    assert convert_volume(7, "ml", "ml") == 7
    record = {"weight": 2, "weight_unit": "oz", "volume": 1, "volume_unit": "cup"}
    assert standardize_units(record) == record
