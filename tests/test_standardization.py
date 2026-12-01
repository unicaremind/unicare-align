from unicare_align import standardize_record, standardize_records


def test_format_rules_are_deterministic_and_preserve_unknown_fields():
    result = standardize_record({
        "date": "03/17/2026",
        "active": "yes",
        "gender": "F",
        "source_value": "kept",
    })
    assert result == {
        "date": "2026-03-17T00:00:00Z",
        "active": True,
        "gender": "female",
        "source_value": "kept",
    }


def test_unmappable_values_are_preserved_without_silent_substitution():
    records = standardize_records([{"date": "not-a-date", "gender": "unknown-value"}])
    assert records == [{"date": "not-a-date", "gender": "unknown-value"}]

