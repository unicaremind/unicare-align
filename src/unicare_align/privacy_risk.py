"""Zero-dependency k-anonymity and l-diversity pre-release privacy risk gate.

Evaluates whether a de-identified dataset still carries re-identification risk
from unique or low-frequency quasi-identifier combinations (e.g. age bucket +
sex + site + admission month) and optionally suppresses violating equivalence
classes before dataset release.

Receipts store hashed equivalence-class keys by default so audit artifacts never
leak quasi-identifier values.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Mapping, Sequence

from .models import canonical_digest

PRIVACY_RISK_RULES_VERSION = "privacy-risk-0.1.0"


def _norm_cell(value: Any) -> str:
    if value is None:
        return "<null>"
    text = str(value).strip()
    return text if text else "<empty>"


@dataclass(frozen=True)
class EquivalenceClassRisk:
    """PHI-free audit summary for a violating equivalence class."""

    class_hash: str
    size: int
    distinct_sensitive_counts: Mapping[str, int]
    violations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "class_hash": self.class_hash,
            "size": self.size,
            "distinct_sensitive_counts": dict(sorted(self.distinct_sensitive_counts.items())),
            "violations": list(self.violations),
        }


@dataclass(frozen=True)
class PrivacyRiskReport:
    """Pre-release k-anonymity / l-diversity risk assessment receipt."""

    record_count: int
    equivalence_class_count: int
    quasi_identifiers: tuple[str, ...]
    sensitive_columns: tuple[str, ...]
    target_k: int
    target_l: int | None
    min_k: int
    min_l: Mapping[str, int]
    k_violating_classes: int
    k_violating_records: int
    l_violating_classes: int
    l_violating_records: int
    reidentification_risk_max: float
    reidentification_risk_mean: float
    status: str  # "PASS" | "WARN" | "FAIL"
    violating_classes: tuple[EquivalenceClassRisk, ...]
    report_digest: str
    rules_version: str = PRIVACY_RISK_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_count": self.record_count,
            "equivalence_class_count": self.equivalence_class_count,
            "quasi_identifiers": list(self.quasi_identifiers),
            "sensitive_columns": list(self.sensitive_columns),
            "target_k": self.target_k,
            "target_l": self.target_l,
            "min_k": self.min_k,
            "min_l": dict(sorted(self.min_l.items())),
            "k_violating_classes": self.k_violating_classes,
            "k_violating_records": self.k_violating_records,
            "l_violating_classes": self.l_violating_classes,
            "l_violating_records": self.l_violating_records,
            "reidentification_risk_max": round(self.reidentification_risk_max, 6),
            "reidentification_risk_mean": round(self.reidentification_risk_mean, 6),
            "status": self.status,
            "violating_classes": [v.to_dict() for v in self.violating_classes],
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def _group_equivalence_classes(
    records: Sequence[Mapping[str, Any]],
    quasi_identifiers: tuple[str, ...],
) -> dict[tuple[str, ...], list[Mapping[str, Any]]]:
    classes: dict[tuple[str, ...], list[Mapping[str, Any]]] = {}
    for row in records:
        key = tuple(_norm_cell(row.get(col)) for col in quasi_identifiers)
        classes.setdefault(key, []).append(row)
    return classes


def assess_privacy_risk(
    records: Sequence[Mapping[str, Any]],
    *,
    quasi_identifiers: Sequence[str],
    sensitive_columns: Sequence[str] = (),
    min_k: int = 5,
    min_l: int = 2,
    warn_k: int | None = None,
) -> PrivacyRiskReport:
    """Assess k-anonymity and l-diversity re-identification risk on ``records``."""
    qis = tuple(str(c).strip() for c in quasi_identifiers if str(c).strip())
    sens = tuple(str(c).strip() for c in sensitive_columns if str(c).strip())
    if not qis:
        raise ValueError("at least one quasi_identifier column is required")
    if isinstance(min_k, bool) or not isinstance(min_k, int) or min_k < 1:
        raise ValueError("min_k must be a positive integer")
    if sens and (isinstance(min_l, bool) or not isinstance(min_l, int) or min_l < 1):
        raise ValueError("min_l must be a positive integer")

    materialized = list(records)
    total = len(materialized)
    target_l = min_l if sens else None
    if total == 0:
        body = {
            "record_count": 0,
            "equivalence_class_count": 0,
            "quasi_identifiers": list(qis),
            "sensitive_columns": list(sens),
            "target_k": min_k,
            "target_l": target_l,
            "status": "FAIL",
            "rules_version": PRIVACY_RISK_RULES_VERSION,
        }
        return PrivacyRiskReport(
            record_count=0,
            equivalence_class_count=0,
            quasi_identifiers=qis,
            sensitive_columns=sens,
            target_k=min_k,
            target_l=target_l,
            min_k=0,
            min_l={c: 0 for c in sens},
            k_violating_classes=0,
            k_violating_records=0,
            l_violating_classes=0,
            l_violating_records=0,
            reidentification_risk_max=1.0,
            reidentification_risk_mean=1.0,
            status="FAIL",
            violating_classes=(),
            report_digest=canonical_digest(body),
        )

    classes = _group_equivalence_classes(materialized, qis)
    observed_min_k = min(len(rows) for rows in classes.values())
    observed_min_l: dict[str, int] = {c: len(materialized) for c in sens}

    k_viol_classes = 0
    k_viol_records = 0
    l_viol_classes = 0
    l_viol_records = 0
    violations_out: list[EquivalenceClassRisk] = []

    for key in sorted(classes):
        rows = classes[key]
        size = len(rows)
        distinct_sens: dict[str, int] = {}
        cls_violations: list[str] = []

        if size < min_k:
            k_viol_classes += 1
            k_viol_records += size
            cls_violations.append(f"k<{min_k}")

        l_failed = False
        for col in sens:
            distinct_cnt = len({_norm_cell(r.get(col)) for r in rows})
            distinct_sens[col] = distinct_cnt
            if distinct_cnt < observed_min_l[col]:
                observed_min_l[col] = distinct_cnt
            if distinct_cnt < min_l:
                l_failed = True
                cls_violations.append(f"l({col})<{min_l}")
        if l_failed:
            l_viol_classes += 1
            l_viol_records += size

        if cls_violations:
            chash = sha256("|".join(key).encode("utf-8")).hexdigest()[:16]
            violations_out.append(
                EquivalenceClassRisk(
                    class_hash=chash,
                    size=size,
                    distinct_sensitive_counts=distinct_sens,
                    violations=tuple(cls_violations),
                )
            )

    if k_viol_classes > 0 or l_viol_classes > 0:
        status = "FAIL"
    elif warn_k is not None and observed_min_k < warn_k:
        status = "WARN"
    else:
        status = "PASS"

    risk_max = 1.0 / observed_min_k
    risk_mean = len(classes) / total

    body = {
        "record_count": total,
        "equivalence_class_count": len(classes),
        "quasi_identifiers": list(qis),
        "sensitive_columns": list(sens),
        "target_k": min_k,
        "target_l": target_l,
        "min_k": observed_min_k,
        "min_l": dict(sorted(observed_min_l.items())),
        "k_violating_classes": k_viol_classes,
        "k_violating_records": k_viol_records,
        "l_violating_classes": l_viol_classes,
        "l_violating_records": l_viol_records,
        "status": status,
        "rules_version": PRIVACY_RISK_RULES_VERSION,
    }
    return PrivacyRiskReport(
        record_count=total,
        equivalence_class_count=len(classes),
        quasi_identifiers=qis,
        sensitive_columns=sens,
        target_k=min_k,
        target_l=target_l,
        min_k=observed_min_k,
        min_l=observed_min_l,
        k_violating_classes=k_viol_classes,
        k_violating_records=k_viol_records,
        l_violating_classes=l_viol_classes,
        l_violating_records=l_viol_records,
        reidentification_risk_max=risk_max,
        reidentification_risk_mean=risk_mean,
        status=status,
        violating_classes=tuple(violations_out),
        report_digest=canonical_digest(body),
    )


def suppress_violating_records(
    records: Sequence[Mapping[str, Any]],
    *,
    quasi_identifiers: Sequence[str],
    sensitive_columns: Sequence[str] = (),
    min_k: int = 5,
    min_l: int = 2,
) -> tuple[list[dict[str, Any]], int, PrivacyRiskReport]:
    """Deterministically drop equivalence classes violating k-anonymity or l-diversity."""
    qis = tuple(str(c).strip() for c in quasi_identifiers if str(c).strip())
    sens = tuple(str(c).strip() for c in sensitive_columns if str(c).strip())
    if not qis:
        raise ValueError("at least one quasi_identifier column is required")
    classes = _group_equivalence_classes(records, qis)
    safe_keys: set[tuple[str, ...]] = set()
    for key, rows in classes.items():
        if len(rows) < min_k:
            continue
        if any(len({_norm_cell(r.get(col)) for r in rows}) < min_l for col in sens):
            continue
        safe_keys.add(key)

    retained: list[dict[str, Any]] = []
    suppressed = 0
    for row in records:
        key = tuple(_norm_cell(row.get(col)) for col in qis)
        if key in safe_keys:
            retained.append(dict(row))
        else:
            suppressed += 1

    post_report = assess_privacy_risk(
        retained,
        quasi_identifiers=qis,
        sensitive_columns=sens,
        min_k=min_k,
        min_l=min_l,
    )
    return retained, suppressed, post_report


__all__ = [
    "EquivalenceClassRisk",
    "PRIVACY_RISK_RULES_VERSION",
    "PrivacyRiskReport",
    "assess_privacy_risk",
    "suppress_violating_records",
]
