import pytest

from unicare_align import apply_field_mappings, clean_record, evaluate_record_quality
from unicare_align.cleaning import CLEANING_STAGES


def test_all_eight_stages_run_in_order_and_record_rules_version():
    result = clean_record({"a": 1})
    assert result.stages_completed == CLEANING_STAGES
    assert result.rules_version == "cleaning-legacy-0.1.0"


def test_type_coercion_and_failure_warning():
    result = clean_record(
        {"age": "42", "weight": "x", "flag": "YES", "code": 7},
        {"schema": {"age": "int", "weight": "float", "flag": "bool", "code": "str"}},
    )
    assert result.cleaned_data == {"age": 42, "weight": "x", "flag": True, "code": "7"}
    assert "type_coercion: cannot convert 'weight' to float" in result.warnings


def test_missing_schema_field_and_empty_data_warn():
    assert "schema_validation: empty data" in clean_record({}).warnings
    result = clean_record({"a": 1}, {"schema": {"a": "int", "b": "int"}})
    assert "schema_validation: missing field 'b'" in result.warnings


def test_null_defaults_fill_and_unfilled_nulls_warn():
    result = clean_record({"a": None, "b": None}, {"null_defaults": {"a": 0}})
    assert result.cleaned_data == {"a": 0, "b": None}
    assert result.warnings == ("null_handling: field 'b' is null",)


def test_deduplication_by_keys_and_by_whole_record():
    records = [{"id": 1, "v": "a"}, {"id": 1, "v": "b"}, {"id": 2, "v": "a"}]
    by_key = clean_record({"records": records}, {"dedup_keys": ["id"]})
    assert by_key.cleaned_data["records"] == [records[0], records[2]]
    whole = clean_record({"records": records + [{"v": "a", "id": 2}]})
    assert whole.cleaned_data["records"] == records
    assert sum(w.startswith("deduplication:") for w in whole.warnings) == 1


def test_normalization_strips_top_level_strings_only():
    result = clean_record({"name": "  Ann ", "nested": {"x": " y "}})
    assert result.cleaned_data == {"name": "Ann", "nested": {"x": " y "}}


def test_enrichment_never_overwrites_source_values():
    result = clean_record({"site": "A"}, {"enrichments": {"site": "B"}})
    assert result.cleaned_data == {"site": "A", "_enriched_site": "B"}


def test_semantic_rule_failure_warns_without_changing_data():
    result = clean_record({"icd": "X99"}, {"semantic_rules": {"icd": r"^[A-Z]\d{2}\.\d$"}})
    assert result.cleaned_data == {"icd": "X99"}
    assert result.warnings == ("semantic_validation: 'icd' failed pattern '^[A-Z]\\d{2}\\.\\d$'",)


def test_pass_threshold_is_half_of_scalar_fields_non_null():
    assert clean_record({"a": 1, "b": None}).passed
    failed = clean_record({"a": 1, "b": None, "c": None})
    assert not failed.passed and failed.quality_score == pytest.approx(1 / 3)


def test_input_is_not_mutated():
    data = {"name": " x ", "records": [{"id": 1}, {"id": 1}]}
    clean_record(data, {"dedup_keys": ["id"]})
    assert data == {"name": " x ", "records": [{"id": 1}, {"id": 1}]}


def test_quality_dimensions_and_overall_mean():
    dims = evaluate_record_quality(
        {"hr": 70, "sbp": 300, "code": "A1", "x": None},
        {"range_rules": {"hr": (30, 200), "sbp": (60, 250)}, "pattern_rules": {"code": r"^[A-Z]\d$"}},
    )
    assert dims["completeness"] == 0.75
    assert dims["uniqueness"] == 0.75
    assert dims["range"] == 0.5
    assert dims["pattern"] == 1.0
    assert dims["freshness"] == 1.0
    assert dims["overall"] == pytest.approx((0.75 + 0.75 + 0.5 + 1.0 + 1.0) / 5)


def test_freshness_uses_caller_time_and_requires_it():
    config = {"freshness_threshold_seconds": 100, "last_modified_epoch": 1_000}
    assert evaluate_record_quality({"a": 1}, config, now_epoch=1_050)["freshness"] == 0.5
    assert evaluate_record_quality({"a": 1}, config, now_epoch=2_000)["freshness"] == 0.0
    with pytest.raises(ValueError, match="now_epoch is required"):
        evaluate_record_quality({"a": 1}, config)


def test_field_mappings_copy_only_active_mappings():
    mappings = [
        {"source_field": "zd", "target_field": "diagnosis", "decision_status": "ACTIVE"},
        {"source_field": "xb", "target_field": "gender", "decision_status": "PROPOSED"},
    ]
    data = {"zd": "I10", "xb": "1"}
    assert apply_field_mappings(data, mappings) == {"zd": "I10", "xb": "1", "diagnosis": "I10"}
    assert apply_field_mappings(data, {"mappings": mappings}) == apply_field_mappings(data, mappings)
    assert apply_field_mappings(data, None) == data


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="unsupported cleaning profile"):
        clean_record({}, profile="v2")
