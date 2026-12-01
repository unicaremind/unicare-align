"""Quality dimensions beyond the basic five: aggregation, freshness, consistency, accuracy."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from unicare_align import (
    QUALITY_DIMENSIONS,
    ColumnQualitySpec,
    ConsistencyRule,
    DatasetQualitySpec,
    FieldPredicate,
    QualityProfiler,
    evaluate_consistency,
)

NOW = datetime(2026, 11, 10, tzinfo=timezone.utc)


def test_dimension_names():
    assert QUALITY_DIMENSIONS == ("completeness", "uniqueness", "range", "pattern", "freshness", "accuracy",
                                  "consistency")


def test_one_score_per_dimension_with_per_column_details():
    rows = [{"a": 1, "b": None}, {"a": None, "b": "x"}, {"a": 3, "b": "y"}]
    spec = DatasetQualitySpec(columns=(ColumnQualitySpec("a", required=True), ColumnQualitySpec("b", required=True)))
    result = QualityProfiler().profile(rows, spec)
    (completeness,) = result.breakdown
    assert completeness.score == pytest.approx(4 / 6) and (completeness.evaluated, completeness.passed) == (6, 4)
    assert completeness.details == {"per_column": {"a": pytest.approx(2 / 3), "b": pytest.approx(2 / 3)}}
    assert result.as_service_input() == {"completeness": pytest.approx(4 / 6)}


@pytest.mark.parametrize("age,score", [(timedelta(hours=1), 1.0), (timedelta(hours=36), 0.5), (timedelta(days=3), 0.0)])
def test_freshness_decays_linearly_to_twice_the_threshold(age, score):
    spec = DatasetQualitySpec(freshness_column="at", freshness_threshold_seconds=86400)
    result = QualityProfiler().profile([{"at": (NOW - age).isoformat()}], spec, now=NOW)
    assert result.dimensions["freshness"] == pytest.approx(score)


def test_freshness_without_a_parseable_timestamp_fails_closed():
    spec = DatasetQualitySpec(freshness_column="at", freshness_threshold_seconds=60)
    result = QualityProfiler().profile([{"at": "yesterday"}, {}], spec, now=NOW)
    assert result.dimensions == {"freshness": 0.0}
    assert result.breakdown[0].details == {"reason": "no_parseable_timestamp"}


def test_weights():
    rows = [{"a": None, "p": "X1"}, {"a": 1, "p": "X2"}]
    spec = DatasetQualitySpec(columns=(ColumnQualitySpec("a", required=True), ColumnQualitySpec("p", pattern=r"X\d")),
                              weights={"completeness": 3.0})
    assert QualityProfiler().profile(rows, spec).overall_score == pytest.approx((3 * 0.5 + 1.0) / 4)


RULES = [
    {"if": {"field": "status", "op": "eq", "value": "discharged"}, "then": {"field": "discharge_date", "op": "not_null"},
     "description": "discharged needs a date"},
    {"if": {"field": "age", "op": "lt", "value": 18}, "then": {"field": "ward", "op": "not_in", "value": ["adult_icu"]}},
]


def test_consistency_rules_from_dicts_and_objects():
    rows = [{"status": "discharged", "discharge_date": None, "age": 30},
            {"status": "discharged", "discharge_date": "2026-11-01", "age": "12", "ward": "adult_icu"},
            {"status": "admitted", "age": 40}]
    as_dicts = QualityProfiler().profile(rows, DatasetQualitySpec(consistency_rules=RULES))
    as_objects = QualityProfiler().profile(rows, DatasetQualitySpec(
        consistency_rules=[ConsistencyRule.from_dict(r) for r in RULES]))
    assert as_dicts == as_objects
    assert as_dicts.dimensions == {"consistency": pytest.approx(1 / 3)}
    assert [r["evaluated"] for r in as_dicts.breakdown[0].details["per_rule"]] == [2, 1]


def test_consistency_operators_and_errors():
    row = {"n": "5", "s": "abc", "e": " "}
    check = lambda op, field, value=None: FieldPredicate(field, op, value).evaluate(row)  # noqa: E731
    assert check("gt", "n", 4) and check("lte", "n", "5") and check("ne", "s", "abd")
    assert check("is_null", "e") and not check("not_null", "e") and check("matches", "s", r"a.c")
    assert check("in", "s", ["abc"]) and check("not_in", "s", "abc"), "a non-list value means an empty list"
    with pytest.raises(ValueError, match="unsupported consistency op"):
        check("between", "n", (1, 9))
    with pytest.raises(ValueError, match="'if' and 'then'"):
        ConsistencyRule.from_dict({"if": {"field": "a", "op": "is_null"}})
    assert evaluate_consistency([row], []) == {"score": 1.0, "evaluated": 0, "passed": 0, "per_rule": []}


class Golden:
    def __init__(self, records):
        self.records, self.calls = records, 0

    async def resolve(self, tenant_id, entity_type, row):
        self.calls += 1
        assert (tenant_id, entity_type) == ("T-1", "provider")
        return self.records.get(row.get("id"))


def test_accuracy_against_golden_records_excludes_unmastered_rows():
    rows = [{"id": 1, "name": "Li Lei "}, {"id": 2, "name": "Han"}, {"id": 3, "name": "Wu"}]
    provider = Golden({1: {"full_name": "li lei"}, 2: {"full_name": "Han Meimei"}})
    spec = DatasetQualitySpec(columns=(ColumnQualitySpec("name", accuracy_ref_field="full_name"),), entity_type="provider")
    result = asyncio.run(QualityProfiler().profile_async(rows, spec, accuracy_provider=provider, tenant_id="T-1"))
    assert result.dimensions == {"accuracy": 0.5}
    assert provider.calls == 3
    assert QualityProfiler().profile(rows, spec).dimensions == {}, "accuracy needs profile_async and a provider"
    no_tenant = asyncio.run(QualityProfiler().profile_async(rows, spec, accuracy_provider=provider))
    assert no_tenant.dimensions == {}


def test_specs_are_read_by_attribute():
    @dataclass(frozen=True)
    class HostColumn:
        name: str
        required: bool = True
        unique: bool = False
        min_value: float | None = None
        max_value: float | None = None
        pattern: str | None = None
        accuracy_ref_field: str | None = None

    @dataclass(frozen=True)
    class HostSpec:
        columns: tuple = (HostColumn("a"),)
        freshness_column: str | None = None
        freshness_threshold_seconds: float | None = None
        weights: dict | None = None
        entity_type: str | None = None
        consistency_rules: tuple = ()

    rows = [{"a": 1}, {"a": None}]
    assert QualityProfiler().profile(rows, HostSpec()) == QualityProfiler().profile(
        rows, DatasetQualitySpec(columns=(ColumnQualitySpec("a", required=True),)))
