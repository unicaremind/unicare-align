"""Dataset quality profiling: seven dimensions measured over real rows.

Given rows (an iterable of mappings; pass ``df.to_dict("records")`` for a
DataFrame) and a declarative spec, ``QualityProfiler`` computes one score in
``[0.0, 1.0]`` per applicable dimension, with per-column (or per-rule) details:

* completeness — non-null ratio over ``required`` columns
* uniqueness — distinct/total over non-null values of ``unique`` columns
* range — in-bounds ratio over numeric values of columns with ``min_value``/``max_value``
* pattern — regex fullmatch ratio over non-null values of columns with ``pattern``
* freshness — newest ``freshness_column`` timestamp against the threshold: 1.0 within
  it, linear decay to 0.0 at twice it; no parseable timestamp scores 0.0 (fail closed)
* consistency — cross-field ``if -> then`` rules (see ``unicare_align.consistency``)
* accuracy — ``profile_async`` only: columns with ``accuracy_ref_field`` compared with
  the golden record an ``AccuracyReferenceProvider`` resolves per row; rows with no
  golden record are excluded, not penalized

A dimension with no governing expectation is skipped, not scored 0. The overall
score is the (weighted) mean of the measured dimensions, and 0.0 when nothing was
measured, so an unmeasured dataset cannot pass a quality gate. Deterministic for the
same rows, spec and ``now``.

The semantics are those of the UniCareOS SDK ``QualityProfiler``, which now delegates
here (pinned in tests/test_quality_legacy_pin.py). They replace this module's earlier
simplified profiler (five dimensions, one score per column, overall 1.0 when nothing
was measured). Specs are read by attribute, so a host may pass its own spec objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any, Iterable, Mapping, Protocol, Sequence

from .consistency import ConsistencyRule, evaluate_consistency

DIMENSIONS = ("completeness", "uniqueness", "range", "pattern", "freshness", "accuracy", "consistency")


@dataclass(frozen=True)
class ColumnQualitySpec:
    """Expectations for one column; each dimension applies only when its field is set.

    ``required`` -> completeness, ``unique`` -> uniqueness, ``min_value``/``max_value``
    -> range, ``pattern`` -> pattern, ``accuracy_ref_field`` -> accuracy (the
    golden-record attribute this column must equal).
    """

    name: str
    required: bool = False
    unique: bool = False
    min_value: float | None = None
    max_value: float | None = None
    pattern: str | None = None
    accuracy_ref_field: str | None = None


@dataclass(frozen=True)
class DatasetQualitySpec:
    """Dataset expectations: columns, freshness, weights, accuracy entity, consistency rules.

    ``entity_type`` names the golden-record kind the accuracy provider resolves; it is
    required when a column declares ``accuracy_ref_field``. ``consistency_rules`` are
    ``ConsistencyRule`` objects or their dict form.
    """

    columns: Sequence[ColumnQualitySpec] = field(default_factory=tuple)
    freshness_column: str | None = None
    freshness_threshold_seconds: float | None = None
    weights: Mapping[str, float] | None = None
    entity_type: str | None = None
    consistency_rules: Sequence[Any] = field(default_factory=tuple)


@dataclass(frozen=True)
class DimensionScore:
    dimension: str
    score: float
    evaluated: int
    passed: int
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProfileResult:
    row_count: int
    overall_score: float
    dimensions: Mapping[str, float]
    breakdown: tuple[DimensionScore, ...]

    def as_service_input(self) -> dict[str, float]:
        """``{dimension: score}`` for a quality service or write gate."""
        return dict(self.dimensions)

    def as_quality_report(self, *, block_below: float = 0.5) -> "QualityReport":
        status = "BLOCK" if self.overall_score < block_below else "PASS"
        return QualityReport(status, self.overall_score, tuple(
            f"{item.dimension}:{item.score:.4f}" for item in self.breakdown
            if item.score < block_below
        ))


@dataclass(frozen=True)
class QualityReport:
    status: str
    score: float
    issues: tuple[str, ...] = ()


class AccuracyReferenceProvider(Protocol):
    """Resolves the golden record governing a row: a flat ``{field: value}`` mapping,
    or ``None`` when none governs it. Tenant-scoped."""

    async def resolve(self, tenant_id: str, entity_type: str, row: Mapping[str, Any]) -> Mapping[str, Any] | None:
        ...  # pragma: no cover


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _coerce_number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _values_match(row_value: Any, golden_value: Any) -> bool:
    """Both null matches; one null does not; otherwise compare trimmed, lowercased text."""
    if _is_null(row_value) and _is_null(golden_value):
        return True
    if _is_null(row_value) or _is_null(golden_value):
        return False
    return str(row_value).strip().lower() == str(golden_value).strip().lower()


class QualityProfiler:
    """Computes the quality dimensions of a dataset from real rows and a spec."""

    def profile(
        self,
        rows: Iterable[Mapping[str, Any]],
        spec: Any,
        *,
        now: datetime | None = None,
        strict_determinism: bool = False,
    ) -> ProfileResult:
        """Every dimension except accuracy (which needs a provider; see ``profile_async``)."""
        materialized = list(rows)
        return self._assemble(
            materialized,
            self._self_referential(materialized, spec, now=now, strict_determinism=strict_determinism),
            spec,
        )

    async def profile_async(
        self,
        rows: Iterable[Mapping[str, Any]],
        spec: Any,
        *,
        now: datetime | None = None,
        accuracy_provider: AccuracyReferenceProvider | None = None,
        tenant_id: str | None = None,
        strict_determinism: bool = False,
    ) -> ProfileResult:
        """All seven dimensions; accuracy when a provider, a tenant and ``spec.entity_type``
        are given and a column declares ``accuracy_ref_field``."""
        materialized = list(rows)
        breakdown = self._self_referential(
            materialized, spec, now=now, strict_determinism=strict_determinism
        )
        accuracy = await self._accuracy(materialized, spec, accuracy_provider, tenant_id)
        if accuracy is not None:
            breakdown.append(accuracy)
        return self._assemble(materialized, breakdown, spec)

    def _self_referential(
        self,
        rows: list[Mapping[str, Any]],
        spec: Any,
        *,
        now: datetime | None,
        strict_determinism: bool = False,
    ) -> list[DimensionScore]:
        computed = (
            self._completeness(rows, spec),
            self._uniqueness(rows, spec),
            self._range(rows, spec),
            self._pattern(rows, spec),
            self._freshness(rows, spec, now=now, strict_determinism=strict_determinism),
            self._consistency(rows, spec),
        )
        return [item for item in computed if item is not None]

    def _assemble(self, rows: list[Mapping[str, Any]], breakdown: list[DimensionScore], spec: Any) -> ProfileResult:
        dimensions = {item.dimension: item.score for item in breakdown}
        return ProfileResult(
            row_count=len(rows),
            overall_score=self._weighted_overall(dimensions, spec.weights),
            dimensions=dimensions,
            breakdown=tuple(breakdown),
        )

    def _completeness(self, rows: list[Mapping[str, Any]], spec: Any) -> DimensionScore | None:
        columns = [c.name for c in spec.columns if c.required]
        if not columns:
            return None
        total = non_null = 0
        per_column: dict[str, float] = {}
        for name in columns:
            column_total = len(rows)
            column_non_null = sum(1 for row in rows if not _is_null(row.get(name)))
            total += column_total
            non_null += column_non_null
            per_column[name] = (column_non_null / column_total) if column_total else 1.0
        return DimensionScore("completeness", (non_null / total) if total else 1.0, total, non_null,
                              {"per_column": per_column})

    def _uniqueness(self, rows: list[Mapping[str, Any]], spec: Any) -> DimensionScore | None:
        columns = [c.name for c in spec.columns if c.unique]
        if not columns:
            return None
        total = distinct = 0
        per_column: dict[str, float] = {}
        for name in columns:
            values = [row.get(name) for row in rows if not _is_null(row.get(name))]
            column_distinct = len(set(values))
            total += len(values)
            distinct += column_distinct
            per_column[name] = (column_distinct / len(values)) if values else 1.0
        return DimensionScore("uniqueness", (distinct / total) if total else 1.0, total, distinct,
                              {"per_column": per_column})

    def _range(self, rows: list[Mapping[str, Any]], spec: Any) -> DimensionScore | None:
        columns = [c for c in spec.columns if c.min_value is not None or c.max_value is not None]
        if not columns:
            return None
        total = in_bounds = 0
        per_column: dict[str, float] = {}
        for column in columns:
            column_total = column_in = 0
            for row in rows:
                number = _coerce_number(row.get(column.name))
                if number is None:
                    continue  # non-numeric values are for pattern/completeness
                column_total += 1
                if (column.min_value is None or number >= column.min_value) and \
                        (column.max_value is None or number <= column.max_value):
                    column_in += 1
            total += column_total
            in_bounds += column_in
            per_column[column.name] = (column_in / column_total) if column_total else 1.0
        return DimensionScore("range", (in_bounds / total) if total else 1.0, total, in_bounds,
                              {"per_column": per_column})

    def _pattern(self, rows: list[Mapping[str, Any]], spec: Any) -> DimensionScore | None:
        columns = [c for c in spec.columns if c.pattern]
        if not columns:
            return None
        total = matched = 0
        per_column: dict[str, float] = {}
        for column in columns:
            compiled = re.compile(column.pattern)
            column_total = column_match = 0
            for row in rows:
                value = row.get(column.name)
                if _is_null(value):
                    continue  # nulls are for completeness
                column_total += 1
                if compiled.fullmatch(str(value)):
                    column_match += 1
            total += column_total
            matched += column_match
            per_column[column.name] = (column_match / column_total) if column_total else 1.0
        return DimensionScore("pattern", (matched / total) if total else 1.0, total, matched,
                              {"per_column": per_column})

    def _freshness(
        self,
        rows: list[Mapping[str, Any]],
        spec: Any,
        *,
        now: datetime | None,
        strict_determinism: bool = False,
    ) -> DimensionScore | None:
        if not spec.freshness_column or spec.freshness_threshold_seconds is None:
            return None
        threshold = spec.freshness_threshold_seconds
        if threshold <= 0:
            return None
        implicit_clock = now is None
        if implicit_clock and strict_determinism:
            raise ValueError("now is required when freshness_column is configured under strict_determinism=True")
        reference = now or datetime.now(timezone.utc)
        timestamps = [ts for ts in (_coerce_datetime(row.get(spec.freshness_column)) for row in rows)
                      if ts is not None]
        if not timestamps:
            details: dict[str, Any] = {"reason": "no_parseable_timestamp"}
            if implicit_clock:
                details["implicit_clock"] = True
            return DimensionScore("freshness", 0.0, len(rows), 0, details)
        elapsed = (reference - max(timestamps)).total_seconds()
        if elapsed <= threshold:
            score = 1.0
        elif elapsed >= 2 * threshold:
            score = 0.0
        else:
            score = 1.0 - (elapsed - threshold) / threshold
        score = max(0.0, min(1.0, score))
        details = {"elapsed_seconds": round(elapsed, 3), "threshold_seconds": threshold}
        if implicit_clock:
            details["implicit_clock"] = True
        return DimensionScore("freshness", score, len(rows), len(timestamps), details)

    async def _accuracy(self, rows: list[Mapping[str, Any]], spec: Any, provider: Any,
                        tenant_id: str | None) -> DimensionScore | None:
        columns = [c for c in spec.columns if c.accuracy_ref_field]
        if not columns or provider is None or not tenant_id or not spec.entity_type:
            return None
        total = matched = 0
        per_column: dict[str, float] = {}
        for column in columns:
            column_total = column_matched = 0
            for row in rows:
                golden = await provider.resolve(tenant_id, spec.entity_type, row)
                if golden is None:
                    continue  # not mastered yet: excluded, not penalized
                column_total += 1
                if _values_match(row.get(column.name), golden.get(column.accuracy_ref_field)):
                    column_matched += 1
            total += column_total
            matched += column_matched
            per_column[column.name] = (column_matched / column_total) if column_total else 1.0
        if total == 0:
            return None
        return DimensionScore("accuracy", matched / total, total, matched, {"per_column": per_column})

    def _consistency(self, rows: list[Mapping[str, Any]], spec: Any) -> DimensionScore | None:
        if not spec.consistency_rules:
            return None
        rules = []
        for rule in spec.consistency_rules:
            if isinstance(rule, Mapping):
                rules.append(ConsistencyRule.from_dict(rule))
            elif hasattr(rule, "if_pred") and hasattr(rule, "then_pred"):
                rules.append(rule)
        if not rules:
            return None
        result = evaluate_consistency(rows, rules)
        return DimensionScore("consistency", result["score"], result["evaluated"], result["passed"],
                              {"per_rule": result["per_rule"]})

    @staticmethod
    def _weighted_overall(dimensions: Mapping[str, float], weights: Mapping[str, float] | None) -> float:
        if not dimensions:
            return 0.0  # nothing measured: unverified, so a gate fails closed
        if not weights:
            return sum(dimensions.values()) / len(dimensions)
        numerator = denominator = 0.0
        for name, score in dimensions.items():
            weight = float(weights.get(name, 1.0))
            numerator += weight * score
            denominator += weight
        return (numerator / denominator) if denominator else 0.0
