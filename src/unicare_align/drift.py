"""Deterministic, zero-dependency data drift detection for healthcare datasets.

Supports building serializable ``BaselineProfile`` snapshots and comparing new
batches against them without external statistical libraries:

* Numeric columns — quantile-binned Population Stability Index (PSI), median
  (p50) / p90 shift, and null-rate delta
* Categorical / coded columns — base-2 Jensen-Shannon Divergence (JSD in [0, 1]),
  unseen category detection, and null-rate delta
* Confidence / mapping columns — unmapped/check-rate surge detection (e.g.
  ``CanonicalTransformer`` fields marked ``"check"``)

All computations are pure and deterministic over input rows and baseline specs.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Iterable, Mapping, Sequence

from .models import canonical_digest

DRIFT_RULES_VERSION = "drift-0.1.0"
_EPS = 1e-6


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _to_finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _bin_proportions(values: Sequence[float], edges: Sequence[float]) -> tuple[float, ...]:
    """Bucket ``values`` using interior split points ``edges`` into ``len(edges) + 1`` bins."""
    n_bins = len(edges) + 1
    if not values:
        return tuple(0.0 for _ in range(n_bins))
    counts = [0] * n_bins
    for v in values:
        idx = 0
        while idx < len(edges) and v > edges[idx]:
            idx += 1
        counts[idx] += 1
    total = float(len(values))
    return tuple(c / total for c in counts)


def compute_psi(expected: Sequence[float], actual: Sequence[float]) -> float:
    """Population Stability Index between two aligned bin-proportion vectors."""
    if len(expected) != len(actual) or not expected:
        raise ValueError("expected and actual proportion vectors must be non-empty and equal length")
    psi = 0.0
    for e, a in zip(expected, actual):
        e_safe = max(float(e), _EPS)
        a_safe = max(float(a), _EPS)
        psi += (a_safe - e_safe) * math.log(a_safe / e_safe)
    return max(0.0, psi)


def compute_jsd(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    """Base-2 Jensen-Shannon Divergence between two discrete distributions (in [0.0, 1.0])."""
    keys = sorted(set(p) | set(q))
    if not keys:
        return 0.0
    div = 0.0
    for k in keys:
        pk = max(float(p.get(k, 0.0)), 0.0)
        qk = max(float(q.get(k, 0.0)), 0.0)
        mk = 0.5 * (pk + qk)
        if mk <= 0.0:
            continue
        if pk > 0.0:
            div += 0.5 * pk * math.log2(pk / mk)
        if qk > 0.0:
            div += 0.5 * qk * math.log2(qk / mk)
    return max(0.0, min(1.0, div))


@dataclass(frozen=True)
class NumericColumnBaseline:
    column: str
    count: int
    null_rate: float
    mean: float
    p10: float
    p50: float
    p90: float
    bin_edges: tuple[float, ...]
    bin_proportions: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "count": self.count,
            "null_rate": self.null_rate,
            "mean": self.mean,
            "p10": self.p10,
            "p50": self.p50,
            "p90": self.p90,
            "bin_edges": list(self.bin_edges),
            "bin_proportions": list(self.bin_proportions),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "NumericColumnBaseline":
        return cls(
            column=str(data["column"]),
            count=int(data["count"]),
            null_rate=float(data["null_rate"]),
            mean=float(data["mean"]),
            p10=float(data["p10"]),
            p50=float(data["p50"]),
            p90=float(data["p90"]),
            bin_edges=tuple(float(x) for x in data["bin_edges"]),
            bin_proportions=tuple(float(x) for x in data["bin_proportions"]),
        )


@dataclass(frozen=True)
class CategoricalColumnBaseline:
    column: str
    count: int
    null_rate: float
    proportions: Mapping[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "count": self.count,
            "null_rate": self.null_rate,
            "proportions": dict(sorted(self.proportions.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CategoricalColumnBaseline":
        return cls(
            column=str(data["column"]),
            count=int(data["count"]),
            null_rate=float(data["null_rate"]),
            proportions={str(k): float(v) for k, v in data["proportions"].items()},
        )


@dataclass(frozen=True)
class UnmappedRateBaseline:
    column: str
    count: int
    unmapped_rate: float
    unmapped_values: tuple[str, ...] = ("check", "unmapped", "unknown")

    def to_dict(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "count": self.count,
            "unmapped_rate": self.unmapped_rate,
            "unmapped_values": list(self.unmapped_values),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "UnmappedRateBaseline":
        return cls(
            column=str(data["column"]),
            count=int(data["count"]),
            unmapped_rate=float(data["unmapped_rate"]),
            unmapped_values=tuple(str(v) for v in data.get("unmapped_values", ("check", "unmapped", "unknown"))),
        )


@dataclass(frozen=True)
class BaselineProfile:
    profile_id: str
    row_count: int
    numeric: tuple[NumericColumnBaseline, ...]
    categorical: tuple[CategoricalColumnBaseline, ...]
    unmapped: tuple[UnmappedRateBaseline, ...] = ()
    rules_version: str = DRIFT_RULES_VERSION
    profile_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "row_count": self.row_count,
            "numeric": [c.to_dict() for c in self.numeric],
            "categorical": [c.to_dict() for c in self.categorical],
            "unmapped": [c.to_dict() for c in self.unmapped],
            "rules_version": self.rules_version,
            "profile_digest": self.profile_digest,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BaselineProfile":
        return cls(
            profile_id=str(data["profile_id"]),
            row_count=int(data["row_count"]),
            numeric=tuple(NumericColumnBaseline.from_dict(x) for x in data.get("numeric", ())),
            categorical=tuple(CategoricalColumnBaseline.from_dict(x) for x in data.get("categorical", ())),
            unmapped=tuple(UnmappedRateBaseline.from_dict(x) for x in data.get("unmapped", ())),
            rules_version=str(data.get("rules_version", DRIFT_RULES_VERSION)),
            profile_digest=str(data.get("profile_digest", "")),
        )


@dataclass(frozen=True)
class ColumnDriftResult:
    column: str
    kind: str  # "numeric" | "categorical" | "unmapped"
    status: str  # "OK" | "WARN" | "ALERT"
    metric_name: str
    metric_value: float
    null_rate_delta: float
    details: Mapping[str, Any]


@dataclass(frozen=True)
class DriftReport:
    status: str  # "OK" | "WARN" | "ALERT"
    baseline_profile_id: str
    baseline_digest: str
    observed_row_count: int
    columns: tuple[ColumnDriftResult, ...]
    rules_version: str = DRIFT_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "baseline_profile_id": self.baseline_profile_id,
            "baseline_digest": self.baseline_digest,
            "observed_row_count": self.observed_row_count,
            "columns": [
                {
                    "column": c.column,
                    "kind": c.kind,
                    "status": c.status,
                    "metric_name": c.metric_name,
                    "metric_value": c.metric_value,
                    "null_rate_delta": c.null_rate_delta,
                    "details": dict(c.details),
                }
                for c in self.columns
            ],
            "rules_version": self.rules_version,
        }


def build_baseline_profile(
    rows: Iterable[Mapping[str, Any]],
    *,
    numeric_columns: Sequence[str] = (),
    categorical_columns: Sequence[str] = (),
    unmapped_columns: Sequence[str] = (),
    unmapped_values: Sequence[str] = ("check", "unmapped", "unknown"),
    profile_id: str = "baseline-v1",
    num_bins: int = 10,
) -> BaselineProfile:
    """Build a deterministic, serializable ``BaselineProfile`` from reference rows."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("profile_id is required")
    if not isinstance(num_bins, int) or num_bins < 2:
        raise ValueError("num_bins must be an integer >= 2")
    materialized = list(rows)
    if not materialized:
        raise ValueError("baseline requires at least one row")

    total = len(materialized)
    numeric_specs: list[NumericColumnBaseline] = []
    for col in numeric_columns:
        vals = sorted(
            num for row in materialized if (num := _to_finite_float(row.get(col))) is not None
        )
        null_count = sum(1 for row in materialized if _is_null(row.get(col)))
        if vals:
            raw_edges = [_quantile(vals, i / num_bins) for i in range(1, num_bins)]
            # Deduplicate interior edges so constant/low-cardinality columns stay well-defined.
            edges: list[float] = []
            for e in raw_edges:
                if not edges or e > edges[-1]:
                    edges.append(e)
            props = _bin_proportions(vals, edges)
            mean_val = sum(vals) / len(vals)
            p10, p50, p90 = _quantile(vals, 0.1), _quantile(vals, 0.5), _quantile(vals, 0.9)
        else:
            edges, props, mean_val, p10, p50, p90 = [], (0.0,), 0.0, 0.0, 0.0, 0.0
        numeric_specs.append(
            NumericColumnBaseline(
                column=col,
                count=len(vals),
                null_rate=null_count / total,
                mean=mean_val,
                p10=p10,
                p50=p50,
                p90=p90,
                bin_edges=tuple(edges),
                bin_proportions=props,
            )
        )

    cat_specs: list[CategoricalColumnBaseline] = []
    for col in categorical_columns:
        counts: dict[str, int] = {}
        null_count = 0
        for row in materialized:
            val = row.get(col)
            if _is_null(val):
                null_count += 1
            else:
                key = str(val).strip()
                counts[key] = counts.get(key, 0) + 1
        non_null = sum(counts.values())
        props_map = {k: v / non_null for k, v in sorted(counts.items())} if non_null else {}
        cat_specs.append(
            CategoricalColumnBaseline(
                column=col,
                count=non_null,
                null_rate=null_count / total,
                proportions=props_map,
            )
        )

    unmapped_set = {str(v).strip().lower() for v in unmapped_values}
    unmapped_specs: list[UnmappedRateBaseline] = []
    for col in unmapped_columns:
        non_null = 0
        flagged = 0
        for row in materialized:
            val = row.get(col)
            if _is_null(val):
                continue
            non_null += 1
            if str(val).strip().lower() in unmapped_set:
                flagged += 1
        unmapped_specs.append(
            UnmappedRateBaseline(
                column=col,
                count=non_null,
                unmapped_rate=(flagged / non_null) if non_null else 0.0,
                unmapped_values=tuple(sorted(unmapped_set)),
            )
        )

    payload = {
        "profile_id": profile_id.strip(),
        "row_count": total,
        "numeric": [c.to_dict() for c in numeric_specs],
        "categorical": [c.to_dict() for c in cat_specs],
        "unmapped": [c.to_dict() for c in unmapped_specs],
        "rules_version": DRIFT_RULES_VERSION,
    }
    digest = canonical_digest(payload)
    return BaselineProfile(
        profile_id=profile_id.strip(),
        row_count=total,
        numeric=tuple(numeric_specs),
        categorical=tuple(cat_specs),
        unmapped=tuple(unmapped_specs),
        rules_version=DRIFT_RULES_VERSION,
        profile_digest=digest,
    )


def _rank_status(statuses: Iterable[str]) -> str:
    order = {"OK": 0, "WARN": 1, "ALERT": 2}
    best = "OK"
    for s in statuses:
        if order[s] > order[best]:
            best = s
    return best


def _threshold_status(value: float, warn: float, alert: float) -> str:
    if value >= alert:
        return "ALERT"
    if value >= warn:
        return "WARN"
    return "OK"


def detect_drift(
    rows: Iterable[Mapping[str, Any]],
    baseline: BaselineProfile,
    *,
    psi_warn: float = 0.1,
    psi_alert: float = 0.25,
    jsd_warn: float = 0.1,
    jsd_alert: float = 0.25,
    null_delta_warn: float = 0.05,
    null_delta_alert: float = 0.15,
    unmapped_delta_warn: float = 0.05,
    unmapped_delta_alert: float = 0.15,
) -> DriftReport:
    """Compare observed ``rows`` against ``baseline`` and classify drift as OK/WARN/ALERT."""
    materialized = list(rows)
    if not materialized:
        return DriftReport(
            status="ALERT",
            baseline_profile_id=baseline.profile_id,
            baseline_digest=baseline.profile_digest,
            observed_row_count=0,
            columns=(),
        )

    total = len(materialized)
    results: list[ColumnDriftResult] = []

    for spec in baseline.numeric:
        vals = sorted(
            num for row in materialized if (num := _to_finite_float(row.get(spec.column))) is not None
        )
        null_rate = sum(1 for row in materialized if _is_null(row.get(spec.column))) / total
        null_delta = abs(null_rate - spec.null_rate)
        obs_props = _bin_proportions(vals, spec.bin_edges)
        psi = compute_psi(spec.bin_proportions, obs_props)
        obs_p50 = _quantile(vals, 0.5) if vals else 0.0
        obs_p90 = _quantile(vals, 0.9) if vals else 0.0
        col_status = _rank_status((
            _threshold_status(psi, psi_warn, psi_alert),
            _threshold_status(null_delta, null_delta_warn, null_delta_alert),
        ))
        results.append(
            ColumnDriftResult(
                column=spec.column,
                kind="numeric",
                status=col_status,
                metric_name="psi",
                metric_value=round(psi, 6),
                null_rate_delta=round(null_delta, 6),
                details={
                    "baseline_p50": spec.p50,
                    "observed_p50": obs_p50,
                    "p50_delta": round(obs_p50 - spec.p50, 6),
                    "baseline_p90": spec.p90,
                    "observed_p90": obs_p90,
                    "p90_delta": round(obs_p90 - spec.p90, 6),
                    "observed_count": len(vals),
                },
            )
        )

    for spec in baseline.categorical:
        counts: dict[str, int] = {}
        null_count = 0
        for row in materialized:
            val = row.get(spec.column)
            if _is_null(val):
                null_count += 1
            else:
                key = str(val).strip()
                counts[key] = counts.get(key, 0) + 1
        non_null = sum(counts.values())
        obs_props = {k: v / non_null for k, v in sorted(counts.items())} if non_null else {}
        null_delta = abs((null_count / total) - spec.null_rate)
        jsd = compute_jsd(spec.proportions, obs_props)
        unseen = sorted(set(obs_props) - set(spec.proportions))
        unseen_rate = sum(obs_props[k] for k in unseen)
        col_status = _rank_status((
            _threshold_status(jsd, jsd_warn, jsd_alert),
            _threshold_status(null_delta, null_delta_warn, null_delta_alert),
        ))
        results.append(
            ColumnDriftResult(
                column=spec.column,
                kind="categorical",
                status=col_status,
                metric_name="jsd",
                metric_value=round(jsd, 6),
                null_rate_delta=round(null_delta, 6),
                details={
                    "unseen_categories": unseen,
                    "unseen_rate": round(unseen_rate, 6),
                    "observed_count": non_null,
                },
            )
        )

    for spec in baseline.unmapped:
        flagged_set = set(spec.unmapped_values)
        non_null = 0
        flagged = 0
        for row in materialized:
            val = row.get(spec.column)
            if _is_null(val):
                continue
            non_null += 1
            if str(val).strip().lower() in flagged_set:
                flagged += 1
        obs_rate = (flagged / non_null) if non_null else 0.0
        delta = max(0.0, obs_rate - spec.unmapped_rate)
        col_status = _threshold_status(delta, unmapped_delta_warn, unmapped_delta_alert)
        results.append(
            ColumnDriftResult(
                column=spec.column,
                kind="unmapped",
                status=col_status,
                metric_name="unmapped_rate_delta",
                metric_value=round(delta, 6),
                null_rate_delta=0.0,
                details={
                    "baseline_unmapped_rate": round(spec.unmapped_rate, 6),
                    "observed_unmapped_rate": round(obs_rate, 6),
                    "observed_count": non_null,
                },
            )
        )

    overall = _rank_status(item.status for item in results)
    return DriftReport(
        status=overall,
        baseline_profile_id=baseline.profile_id,
        baseline_digest=baseline.profile_digest,
        observed_row_count=total,
        columns=tuple(results),
    )


@dataclass(frozen=True)
class SiteComparisonPair:
    """Zero-raw-data distribution & schema comparison between two sites' baselines."""

    site_a: str
    site_b: str
    status: str  # "OK" | "WARN" | "ALERT"
    missing_columns_in_a: tuple[str, ...]
    missing_columns_in_b: tuple[str, ...]
    column_diffs: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "site_a": self.site_a,
            "site_b": self.site_b,
            "status": self.status,
            "missing_columns_in_a": list(self.missing_columns_in_a),
            "missing_columns_in_b": list(self.missing_columns_in_b),
            "column_diffs": [dict(d) for d in self.column_diffs],
        }


@dataclass(frozen=True)
class MultiSiteComparisonReport:
    """Multi-site federated pre-flight comparison built strictly from BaselineProfiles."""

    site_ids: tuple[str, ...]
    status: str  # "OK" | "WARN" | "ALERT"
    pairs: tuple[SiteComparisonPair, ...]
    report_digest: str
    rules_version: str = DRIFT_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "site_ids": list(self.site_ids),
            "status": self.status,
            "pairs": [p.to_dict() for p in self.pairs],
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def compare_site_baselines(
    site_baselines: Mapping[str, BaselineProfile],
    *,
    jsd_warn: float = 0.1,
    jsd_alert: float = 0.25,
    null_delta_warn: float = 0.05,
    null_delta_alert: float = 0.15,
    median_rel_delta_warn: float = 0.15,
    median_rel_delta_alert: float = 0.35,
) -> MultiSiteComparisonReport:
    """Compare multiple sites' ``BaselineProfile`` snapshots without exchanging raw rows."""
    if len(site_baselines) < 2:
        raise ValueError("at least two site baselines are required for comparison")
    site_ids = tuple(sorted(site_baselines))
    pairs: list[SiteComparisonPair] = []

    for i in range(len(site_ids)):
        for j in range(i + 1, len(site_ids)):
            sa, sb = site_ids[i], site_ids[j]
            ba, bb = site_baselines[sa], site_baselines[sb]
            num_a = {c.column: c for c in ba.numeric}
            num_b = {c.column: c for c in bb.numeric}
            cat_a = {c.column: c for c in ba.categorical}
            cat_b = {c.column: c for c in bb.categorical}

            cols_a = set(num_a) | set(cat_a)
            cols_b = set(num_b) | set(cat_b)
            missing_a = tuple(sorted(cols_b - cols_a))
            missing_b = tuple(sorted(cols_a - cols_b))

            statuses: list[str] = ["OK"]
            if missing_a or missing_b:
                statuses.append("ALERT")

            diffs: list[dict[str, Any]] = []
            for col in sorted(set(num_a) & set(num_b)):
                ca, cb = num_a[col], num_b[col]
                null_delta = abs(ca.null_rate - cb.null_rate)
                denom = max(abs(ca.p50), abs(cb.p50), 1e-6)
                med_rel = abs(ca.p50 - cb.p50) / denom
                st = _rank_status((
                    _threshold_status(null_delta, null_delta_warn, null_delta_alert),
                    _threshold_status(med_rel, median_rel_delta_warn, median_rel_delta_alert),
                ))
                statuses.append(st)
                diffs.append({
                    "column": col,
                    "kind": "numeric",
                    "status": st,
                    "p50_a": ca.p50,
                    "p50_b": cb.p50,
                    "median_rel_delta": round(med_rel, 6),
                    "null_rate_delta": round(null_delta, 6),
                })

            for col in sorted(set(cat_a) & set(cat_b)):
                ca, cb = cat_a[col], cat_b[col]
                null_delta = abs(ca.null_rate - cb.null_rate)
                jsd = compute_jsd(ca.proportions, cb.proportions)
                st = _rank_status((
                    _threshold_status(jsd, jsd_warn, jsd_alert),
                    _threshold_status(null_delta, null_delta_warn, null_delta_alert),
                ))
                statuses.append(st)
                diffs.append({
                    "column": col,
                    "kind": "categorical",
                    "status": st,
                    "jsd": round(jsd, 6),
                    "null_rate_delta": round(null_delta, 6),
                })

            pairs.append(
                SiteComparisonPair(
                    site_a=sa,
                    site_b=sb,
                    status=_rank_status(statuses),
                    missing_columns_in_a=missing_a,
                    missing_columns_in_b=missing_b,
                    column_diffs=tuple(diffs),
                )
            )

    overall = _rank_status(p.status for p in pairs)
    body = {
        "site_ids": list(site_ids),
        "status": overall,
        "pairs": [p.to_dict() for p in pairs],
        "rules_version": DRIFT_RULES_VERSION,
    }
    return MultiSiteComparisonReport(
        site_ids=site_ids,
        status=overall,
        pairs=tuple(pairs),
        report_digest=canonical_digest(body),
    )


__all__ = [
    "BaselineProfile",
    "CategoricalColumnBaseline",
    "ColumnDriftResult",
    "DRIFT_RULES_VERSION",
    "DriftReport",
    "MultiSiteComparisonReport",
    "NumericColumnBaseline",
    "SiteComparisonPair",
    "UnmappedRateBaseline",
    "build_baseline_profile",
    "compare_site_baselines",
    "compute_jsd",
    "compute_psi",
    "detect_drift",
]
