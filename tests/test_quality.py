from datetime import datetime, timezone

from unicare_align import ColumnQualitySpec, DatasetQualitySpec, QualityProfiler


def test_profiler_computes_real_dimensions_deterministically():
    rows = [
        {"id": "a", "age": 20, "code": "A1", "at": "2026-01-01T00:00:00Z"},
        {"id": "b", "age": 40, "code": "B2", "at": "2026-01-01T00:00:00Z"},
        {"id": "b", "age": 200, "code": "bad", "at": "2025-01-01T00:00:00Z"},
    ]
    spec = DatasetQualitySpec(
        columns=(
            ColumnQualitySpec("id", required=True, unique=True),
            ColumnQualitySpec("age", min_value=0, max_value=120),
            ColumnQualitySpec("code", pattern=r"[A-Z][0-9]"),
        ),
        freshness_column="at",
        freshness_threshold_seconds=86400,
    )
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    first = QualityProfiler().profile(rows, spec, now=now)
    second = QualityProfiler().profile(rows, spec, now=now)
    assert first == second
    assert first.dimensions["completeness"] == 1.0
    assert first.dimensions["uniqueness"] < 1.0
    assert first.dimensions["range"] < 1.0
    assert first.dimensions["pattern"] < 1.0
    assert first.dimensions["freshness"] == 1.0


def test_a_missing_expectation_is_skipped_and_nothing_measured_fails_closed():
    result = QualityProfiler().profile([{"value": 1}], DatasetQualitySpec())
    assert result.dimensions == {}
    assert result.overall_score == 0.0, "an unmeasured dataset must not pass a gate"
    one = QualityProfiler().profile([{"v": 1}], DatasetQualitySpec(columns=(ColumnQualitySpec("v", required=True),)))
    assert one.dimensions == {"completeness": 1.0} and one.overall_score == 1.0

