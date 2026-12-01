from datetime import datetime

import pytest

from unicare_align import TransformRule, apply_transform_rules, apply_transform_rules_batch

RULES = [
    TransformRule("patient.id", "patient_id", "string"),
    TransformRule("diagnosis.code", "diagnosis_code", "string", transform_func="uppercase"),
    TransformRule("visit.date", "visit_at", "timestamp", required=False),
    TransformRule("vitals.hr", "heart_rate", "int64", required=False, default_value=0),
]


def test_nested_paths_transforms_types_and_defaults():
    out = apply_transform_rules(
        {"patient": {"id": 1001}, "diagnosis": {"code": "c50.9"}, "visit": {"date": "2026/11/08 09:30:00"}},
        RULES,
    )
    assert out == {"patient_id": "1001", "diagnosis_code": "C50.9",
                   "visit_at": datetime(2026, 11, 8, 9, 30), "heart_rate": 0}


def test_required_field_missing_raises():
    with pytest.raises(ValueError, match="Required field missing: patient.id -> patient_id"):
        apply_transform_rules({"diagnosis": {"code": "x"}}, RULES)


def test_unparseable_timestamp_becomes_none_not_an_error():
    out = apply_transform_rules({"patient": {"id": "p"}, "diagnosis": {"code": "x"}, "visit": {"date": "08.11.2026"}},
                                RULES)
    assert out["visit_at"] is None


def test_conversion_failure_names_value_and_type():
    with pytest.raises(ValueError, match="Failed to convert abc to int64"):
        apply_transform_rules({"n": "abc"}, [TransformRule("n", "n", "int64")])


def test_compatibility_quirks_are_kept():
    # Documented in docs/TRANSFORMS.md; explicitly select unicareos-transform-v1.
    out = apply_transform_rules({"f": "false", "s": ""}, [
        TransformRule("f", "flag", "bool"),
        TransformRule("s", "text", "string", transform_func="uppercase"),
    ], profile="unicareos-transform-v1")
    assert out == {"flag": True, "text": None}


def test_custom_transform_overrides_builtin_and_unknown_name_raises():
    out = apply_transform_rules({"x": "a"}, [TransformRule("x", "x", "string", transform_func="uppercase")],
                                transforms={"uppercase": lambda v: v * 2})
    assert out == {"x": "aa"}
    with pytest.raises(ValueError, match="Transform function not found: nope"):
        apply_transform_rules({"x": "a"}, [TransformRule("x", "x", "string", transform_func="nope")])


def test_rule_rejects_unknown_type():
    with pytest.raises(ValueError, match="Unsupported type: decimal"):
        TransformRule("a", "a", "decimal")


def test_batch_reports_every_rejection_with_its_index():
    result = apply_transform_rules_batch(
        [{"n": "1"}, {"n": "x"}, {}, {"n": [1]}],
        [TransformRule("n", "n", "int64")],
    )
    assert result.records == ({"n": 1},)
    assert [(r.index, r.error.split(":")[0]) for r in result.rejected] == [
        (1, "ValueError"), (2, "ValueError"), (3, "ValueError")]
    assert result.rules_version == "transform-0.2.0"
