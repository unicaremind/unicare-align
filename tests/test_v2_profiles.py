from datetime import datetime, timezone
import pytest

from unicare_align import (
    DatasetQualitySpec,
    QualityProfiler,
    TransformRule,
    apply_transform_rules,
    apply_transform_rules_batch,
    clean_record,
)


def test_cleaning_v2_uses_canonical_dedup_and_strict_bool():
    res = clean_record(
        {
            "flag_false": "false",
            "flag_bad": "maybe",
            "records": [{"a": 1, "b": 2}, {"b": 2, "a": 1}],
        },
        {"schema": {"flag_false": "bool", "flag_bad": "bool"}},
        profile="cleaning-v2",
    )
    assert res.rules_version == "cleaning-0.2.0"
    assert res.cleaned_data["flag_false"] is False
    assert res.cleaned_data["flag_bad"] == "maybe"
    assert any("cannot convert 'flag_bad' to bool" in w for w in res.warnings)
    assert len(res.cleaned_data["records"]) == 1


def test_transform_v2_parses_bool_strictly_and_preserves_empty_strings():
    rules = [
        TransformRule("active", "active", "bool"),
        TransformRule("note", "note", "string", transform_func="trim"),
    ]
    out = apply_transform_rules({"active": "false", "note": "   "}, rules, profile="transform-v2")
    assert out == {"active": False, "note": ""}

    with pytest.raises(ValueError, match="Failed to convert"):
        apply_transform_rules({"active": "maybe", "note": "ok"}, rules, profile="transform-v2")

    batch = apply_transform_rules_batch(
        [{"active": "false", "note": ""}, {"active": "not-a-bool", "note": "x"}],
        rules,
        profile="transform-v2",
    )
    assert batch.rules_version == "transform-0.2.0"
    assert batch.records == ({"active": False, "note": ""},)
    assert len(batch.rejected) == 1 and batch.rejected[0].index == 1


def test_quality_profiler_strict_determinism_rejects_implicit_clock():
    spec = DatasetQualitySpec(freshness_column="ts", freshness_threshold_seconds=3600)
    rows = [{"ts": "2026-11-15T00:00:00Z"}]
    profiler = QualityProfiler()

    with pytest.raises(ValueError, match="strict_determinism"):
        profiler.profile(rows, spec, strict_determinism=True)

    # Default remains backward-compatible and marks implicit_clock in details
    compat_res = profiler.profile(rows, spec)
    freshness = next(item for item in compat_res.breakdown if item.dimension == "freshness")
    assert freshness.details.get("implicit_clock") is True

    # Explicit now succeeds under strict_determinism=True and omits implicit_clock
    strict_res = profiler.profile(
        rows, spec, now=datetime(2026, 11, 15, 0, 10, tzinfo=timezone.utc), strict_determinism=True
    )
    strict_freshness = next(item for item in strict_res.breakdown if item.dimension == "freshness")
    assert strict_freshness.score == 1.0
    assert "implicit_clock" not in strict_freshness.details
