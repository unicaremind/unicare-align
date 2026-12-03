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
import math
import re
from typing import Any, Iterable, Mapping, Protocol, Sequence

from .consistency import ConsistencyRule, evaluate_consistency, evaluate_rule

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
            return math.fsum(dimensions.values()) / len(dimensions)
        numerator = denominator = 0.0
        for name, score in dimensions.items():
            weight = float(weights.get(name, 1.0))
            numerator += weight * score
            denominator += weight
        return (numerator / denominator) if denominator else 0.0


class QualityAccumulator:
    """Streaming, mergeable accumulator producing the same scores as ``QualityProfiler.profile``.

    Processes rows chunk by chunk without holding the full dataset in memory for
    completeness, range, pattern, freshness, and consistency. Multiple accumulators
    built over disjoint partitions with the same spec can be combined via ``merge()``.
    """

    def __init__(self, spec: Any, *, max_unique_tracked: int | None = None) -> None:
        if max_unique_tracked is not None and (
            isinstance(max_unique_tracked, bool) or not isinstance(max_unique_tracked, int) or max_unique_tracked < 1
        ):
            raise ValueError("max_unique_tracked must be a positive integer")
        self._spec = spec
        self._max_unique_tracked = max_unique_tracked
        self._row_count = 0
        self._required_cols = [c.name for c in spec.columns if c.required]
        self._comp_non_null = {name: 0 for name in self._required_cols}

        self._unique_cols = [c.name for c in spec.columns if c.unique]
        self._unique_total = {name: 0 for name in self._unique_cols}
        self._unique_seen: dict[str, set[Any]] = {name: set() for name in self._unique_cols}
        self._unique_capped: dict[str, bool] = {name: False for name in self._unique_cols}

        self._range_cols = [c for c in spec.columns if c.min_value is not None or c.max_value is not None]
        self._range_total = {c.name: 0 for c in self._range_cols}
        self._range_in = {c.name: 0 for c in self._range_cols}

        self._pattern_cols = [(c.name, re.compile(c.pattern)) for c in spec.columns if c.pattern]
        self._pattern_total = {name: 0 for name, _ in self._pattern_cols}
        self._pattern_matched = {name: 0 for name, _ in self._pattern_cols}

        self._max_timestamp: datetime | None = None
        self._parsed_timestamps = 0

        self._consistency_rules: list[ConsistencyRule] = []
        for rule in spec.consistency_rules or ():
            if isinstance(rule, Mapping):
                self._consistency_rules.append(ConsistencyRule.from_dict(rule))
            elif hasattr(rule, "if_pred") and hasattr(rule, "then_pred"):
                self._consistency_rules.append(rule)
        self._cons_eval = [0] * len(self._consistency_rules)
        self._cons_pass = [0] * len(self._consistency_rules)

    def update(self, rows: Iterable[Mapping[str, Any]]) -> "QualityAccumulator":
        """Ingest one chunk or stream of rows."""
        fresh_col = self._spec.freshness_column
        fresh_enabled = bool(fresh_col and (self._spec.freshness_threshold_seconds or 0) > 0)
        for row in rows:
            self._row_count += 1
            for name in self._required_cols:
                if not _is_null(row.get(name)):
                    self._comp_non_null[name] += 1
            for name in self._unique_cols:
                val = row.get(name)
                if not _is_null(val):
                    self._unique_total[name] += 1
                    seen = self._unique_seen[name]
                    if self._max_unique_tracked is None or val in seen or len(seen) < self._max_unique_tracked:
                        seen.add(val)
                    else:
                        self._unique_capped[name] = True
            for col in self._range_cols:
                num = _coerce_number(row.get(col.name))
                if num is None:
                    continue
                self._range_total[col.name] += 1
                if (col.min_value is None or num >= col.min_value) and (
                    col.max_value is None or num <= col.max_value
                ):
                    self._range_in[col.name] += 1
            for name, compiled in self._pattern_cols:
                val = row.get(name)
                if _is_null(val):
                    continue
                self._pattern_total[name] += 1
                if compiled.fullmatch(str(val)):
                    self._pattern_matched[name] += 1
            if fresh_enabled:
                ts = _coerce_datetime(row.get(fresh_col))
                if ts is not None:
                    self._parsed_timestamps += 1
                    if self._max_timestamp is None or ts > self._max_timestamp:
                        self._max_timestamp = ts
            for idx, rule in enumerate(self._consistency_rules):
                res = evaluate_rule(rule, row)
                if res is not None:
                    self._cons_eval[idx] += 1
                    if res:
                        self._cons_pass[idx] += 1
        return self

    def merge(self, other: "QualityAccumulator") -> "QualityAccumulator":
        """Merge another accumulator over a disjoint partition with the same spec."""
        if (
            self._required_cols != other._required_cols
            or self._unique_cols != other._unique_cols
            or [c.name for c in self._range_cols] != [c.name for c in other._range_cols]
            or [n for n, _ in self._pattern_cols] != [n for n, _ in other._pattern_cols]
            or len(self._consistency_rules) != len(other._consistency_rules)
        ):
            raise ValueError("cannot merge QualityAccumulators with incompatible specs")
        self._row_count += other._row_count
        for name in self._required_cols:
            self._comp_non_null[name] += other._comp_non_null[name]
        for name in self._unique_cols:
            self._unique_total[name] += other._unique_total[name]
            if other._unique_capped.get(name):
                self._unique_capped[name] = True
            seen = self._unique_seen[name]
            if self._max_unique_tracked is None:
                seen.update(other._unique_seen[name])
            else:
                for val in other._unique_seen[name]:
                    if val in seen or len(seen) < self._max_unique_tracked:
                        seen.add(val)
                    else:
                        self._unique_capped[name] = True
        for col in self._range_cols:
            self._range_total[col.name] += other._range_total[col.name]
            self._range_in[col.name] += other._range_in[col.name]
        for name, _ in self._pattern_cols:
            self._pattern_total[name] += other._pattern_total[name]
            self._pattern_matched[name] += other._pattern_matched[name]
        self._parsed_timestamps += other._parsed_timestamps
        if other._max_timestamp is not None and (
            self._max_timestamp is None or other._max_timestamp > self._max_timestamp
        ):
            self._max_timestamp = other._max_timestamp
        for idx in range(len(self._consistency_rules)):
            self._cons_eval[idx] += other._cons_eval[idx]
            self._cons_pass[idx] += other._cons_pass[idx]
        return self

    def finalize(
        self,
        *,
        now: datetime | None = None,
        strict_determinism: bool = False,
    ) -> ProfileResult:
        """Produce the immutable ``ProfileResult`` matching ``QualityProfiler.profile``."""
        breakdown: list[DimensionScore] = []

        if self._required_cols:
            total = self._row_count * len(self._required_cols)
            non_null = sum(self._comp_non_null.values())
            per_col = {
                name: (self._comp_non_null[name] / self._row_count) if self._row_count else 1.0
                for name in self._required_cols
            }
            breakdown.append(
                DimensionScore("completeness", (non_null / total) if total else 1.0, total, non_null, {"per_column": per_col})
            )

        if self._unique_cols:
            total = sum(self._unique_total.values())
            distinct = sum(len(self._unique_seen[name]) for name in self._unique_cols)
            per_col = {
                name: (len(self._unique_seen[name]) / self._unique_total[name]) if self._unique_total[name] else 1.0
                for name in self._unique_cols
            }
            uniq_details: dict[str, Any] = {"per_column": per_col}
            capped = [name for name in self._unique_cols if self._unique_capped.get(name)]
            if capped:
                uniq_details["capped_columns"] = capped
                uniq_details["max_unique_tracked"] = self._max_unique_tracked
            breakdown.append(
                DimensionScore("uniqueness", (distinct / total) if total else 1.0, total, distinct, uniq_details)
            )

        if self._range_cols:
            total = sum(self._range_total.values())
            in_bounds = sum(self._range_in.values())
            per_col = {
                c.name: (self._range_in[c.name] / self._range_total[c.name]) if self._range_total[c.name] else 1.0
                for c in self._range_cols
            }
            breakdown.append(
                DimensionScore("range", (in_bounds / total) if total else 1.0, total, in_bounds, {"per_column": per_col})
            )

        if self._pattern_cols:
            total = sum(self._pattern_total.values())
            matched = sum(self._pattern_matched.values())
            per_col = {
                name: (self._pattern_matched[name] / self._pattern_total[name]) if self._pattern_total[name] else 1.0
                for name, _ in self._pattern_cols
            }
            breakdown.append(
                DimensionScore("pattern", (matched / total) if total else 1.0, total, matched, {"per_column": per_col})
            )

        threshold = self._spec.freshness_threshold_seconds
        if self._spec.freshness_column and threshold is not None and threshold > 0:
            implicit_clock = now is None
            if implicit_clock and strict_determinism:
                raise ValueError("now is required when freshness_column is configured under strict_determinism=True")
            reference = now or datetime.now(timezone.utc)
            if self._max_timestamp is None:
                details: dict[str, Any] = {"reason": "no_parseable_timestamp"}
                if implicit_clock:
                    details["implicit_clock"] = True
                breakdown.append(DimensionScore("freshness", 0.0, self._row_count, 0, details))
            else:
                elapsed = (reference - self._max_timestamp).total_seconds()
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
                breakdown.append(
                    DimensionScore("freshness", score, self._row_count, self._parsed_timestamps, details)
                )

        if self._consistency_rules:
            total_eval = sum(self._cons_eval)
            total_pass = sum(self._cons_pass)
            per_rule = [
                {
                    "description": rule.description,
                    "evaluated": self._cons_eval[idx],
                    "passed": self._cons_pass[idx],
                    "score": (self._cons_pass[idx] / self._cons_eval[idx]) if self._cons_eval[idx] else 1.0,
                }
                for idx, rule in enumerate(self._consistency_rules)
            ]
            breakdown.append(
                DimensionScore(
                    "consistency",
                    (total_pass / total_eval) if total_eval else 1.0,
                    total_eval,
                    total_pass,
                    {"per_rule": per_rule},
                )
            )

        dimensions = {item.dimension: item.score for item in breakdown}
        return ProfileResult(
            row_count=self._row_count,
            overall_score=QualityProfiler._weighted_overall(dimensions, self._spec.weights),
            dimensions=dimensions,
            breakdown=tuple(breakdown),
        )
