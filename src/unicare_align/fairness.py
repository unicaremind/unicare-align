"""Zero-dependency subgroup fairness, representation, and missingness disparity audit.

Produces deterministic, PHI-free subgroup audit reports suitable for healthcare
AI regulatory documentation (NMPA / FDA PCCP / EU AI Act / dataset datasheets):

* Subgroup representation counts & proportions (underrepresentation alerts)
* Per-feature missingness disparity across subgroups
* Positive-label rate disparity / skew across subgroups (when ``label_column`` is given)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .models import canonical_digest

FAIRNESS_RULES_VERSION = "fairness-0.1.0"


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _rank_status(statuses: Iterable[str]) -> str:
    order = {"OK": 0, "WARN": 1, "ALERT": 2}
    best = "OK"
    for s in statuses:
        if order[s] > order[best]:
            best = s
    return best


@dataclass(frozen=True)
class SubgroupMetrics:
    """Representation, missingness, and label statistics for one subgroup value."""

    group_value: str
    count: int
    proportion: float
    missing_rates: Mapping[str, float]
    positive_rate: float | None
    alerts: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "group_value": self.group_value,
            "count": self.count,
            "proportion": round(self.proportion, 6),
            "missing_rates": {k: round(v, 6) for k, v in sorted(self.missing_rates.items())},
            "alerts": list(self.alerts),
        }
        if self.positive_rate is not None:
            payload["positive_rate"] = round(self.positive_rate, 6)
        return payload


@dataclass(frozen=True)
class SubgroupAuditResult:
    """Disparity summary across all subgroups of one demographic/site attribute."""

    attribute: str
    total_count: int
    subgroups: tuple[SubgroupMetrics, ...]
    max_missingness_gap: float
    max_positive_rate_gap: float | None
    status: str  # "OK" | "WARN" | "ALERT"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "attribute": self.attribute,
            "total_count": self.total_count,
            "subgroups": [s.to_dict() for s in self.subgroups],
            "max_missingness_gap": round(self.max_missingness_gap, 6),
            "status": self.status,
        }
        if self.max_positive_rate_gap is not None:
            payload["max_positive_rate_gap"] = round(self.max_positive_rate_gap, 6)
        return payload


@dataclass(frozen=True)
class FairnessAuditReport:
    """Content-addressed subgroup fairness & representation audit report."""

    record_count: int
    audits: tuple[SubgroupAuditResult, ...]
    status: str  # "OK" | "WARN" | "ALERT"
    report_digest: str
    rules_version: str = FAIRNESS_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_count": self.record_count,
            "status": self.status,
            "audits": [a.to_dict() for a in self.audits],
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def audit_subgroup_fairness(
    records: Sequence[Mapping[str, Any]],
    *,
    group_columns: Sequence[str],
    feature_columns: Sequence[str] = (),
    label_column: str | None = None,
    positive_label: Any = 1,
    min_group_proportion: float = 0.05,
    min_group_count: int = 5,
    missingness_gap_warn: float = 0.10,
    missingness_gap_alert: float = 0.25,
    positive_rate_gap_warn: float = 0.15,
    positive_rate_gap_alert: float = 0.30,
) -> FairnessAuditReport:
    """Audit subgroup representation, missingness disparity, and label skew."""
    if not group_columns:
        raise ValueError("at least one group_column is required")
    materialized = list(records)
    total = len(materialized)
    if total == 0:
        body = {
            "record_count": 0,
            "status": "ALERT",
            "audits": [],
            "rules_version": FAIRNESS_RULES_VERSION,
        }
        return FairnessAuditReport(
            record_count=0,
            audits=(),
            status="ALERT",
            report_digest=canonical_digest(body),
        )

    audits: list[SubgroupAuditResult] = []
    for attr in group_columns:
        buckets: dict[str, list[Mapping[str, Any]]] = {}
        for row in materialized:
            raw = row.get(attr)
            gkey = "<missing>" if _is_null(raw) else str(raw).strip()
            buckets.setdefault(gkey, []).append(row)

        subgroups: list[SubgroupMetrics] = []
        per_feature_rates: dict[str, list[float]] = {f: [] for f in feature_columns}
        pos_rates: list[float] = []
        attr_statuses: list[str] = ["OK"]

        for gkey in sorted(buckets):
            rows_g = buckets[gkey]
            cnt = len(rows_g)
            prop = cnt / total
            alerts: list[str] = []
            if cnt < min_group_count or prop < min_group_proportion:
                alerts.append("UNDERREPRESENTED")
                attr_statuses.append("WARN")

            missing_rates: dict[str, float] = {}
            for feat in feature_columns:
                m_rate = sum(1 for r in rows_g if _is_null(r.get(feat))) / cnt
                missing_rates[feat] = m_rate
                per_feature_rates[feat].append(m_rate)

            pos_rate: float | None = None
            if label_column is not None:
                labeled = [r.get(label_column) for r in rows_g if not _is_null(r.get(label_column))]
                if labeled:
                    pos_rate = sum(1 for v in labeled if v == positive_label) / len(labeled)
                    pos_rates.append(pos_rate)

            subgroups.append(
                SubgroupMetrics(
                    group_value=gkey,
                    count=cnt,
                    proportion=prop,
                    missing_rates=missing_rates,
                    positive_rate=pos_rate,
                    alerts=tuple(alerts),
                )
            )

        max_miss_gap = 0.0
        for rates in per_feature_rates.values():
            if len(rates) >= 2:
                gap = max(rates) - min(rates)
                if gap > max_miss_gap:
                    max_miss_gap = gap
        if max_miss_gap >= missingness_gap_alert:
            attr_statuses.append("ALERT")
        elif max_miss_gap >= missingness_gap_warn:
            attr_statuses.append("WARN")

        max_pos_gap: float | None = None
        if label_column is not None and len(pos_rates) >= 2:
            max_pos_gap = max(pos_rates) - min(pos_rates)
            if max_pos_gap >= positive_rate_gap_alert:
                attr_statuses.append("ALERT")
            elif max_pos_gap >= positive_rate_gap_warn:
                attr_statuses.append("WARN")

        audits.append(
            SubgroupAuditResult(
                attribute=attr,
                total_count=total,
                subgroups=tuple(subgroups),
                max_missingness_gap=max_miss_gap,
                max_positive_rate_gap=max_pos_gap,
                status=_rank_status(attr_statuses),
            )
        )

    overall = _rank_status(a.status for a in audits)
    body = {
        "record_count": total,
        "status": overall,
        "audits": [a.to_dict() for a in audits],
        "rules_version": FAIRNESS_RULES_VERSION,
    }
    return FairnessAuditReport(
        record_count=total,
        audits=tuple(audits),
        status=overall,
        report_digest=canonical_digest(body),
    )


__all__ = [
    "FAIRNESS_RULES_VERSION",
    "FairnessAuditReport",
    "SubgroupAuditResult",
    "SubgroupMetrics",
    "audit_subgroup_fairness",
]
