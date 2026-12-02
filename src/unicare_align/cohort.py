"""Zero-dependency deterministic cohort inclusion/exclusion engine with CONSORT attrition funnel.

Evaluates declarative clinical inclusion and exclusion criteria sequentially
over tabular/event records, reporting exact record-level and unique-patient-level
attrition counts at every step with a content-addressed ``cohort_digest``.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Sequence

from .models import canonical_digest

COHORT_RULES_VERSION = "cohort-0.1.0"
SUPPORTED_COHORT_OPS = (
    "eq", "ne", "gt", "ge", "lt", "le",
    "in", "not_in", "prefix", "regex",
    "not_null", "is_null", "contains",
)


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class CohortCriterion:
    """Declarative inclusion or exclusion rule for clinical cohort assembly."""

    criterion_id: str
    kind: str  # "include" | "exclude"
    field: str
    op: str
    value: Any = None
    description: str = ""

    def __post_init__(self) -> None:
        if not self.criterion_id.strip():
            raise ValueError("criterion_id must be non-empty")
        if self.kind not in ("include", "exclude"):
            raise ValueError("kind must be 'include' or 'exclude'")
        if not self.field.strip():
            raise ValueError("field must be non-empty")
        if self.op not in SUPPORTED_COHORT_OPS:
            raise ValueError(f"unsupported cohort operator: {self.op!r}")

    def matches(self, record: Mapping[str, Any]) -> bool:
        val = record.get(self.field)
        op = self.op
        if op == "is_null":
            return _is_null(val)
        if op == "not_null":
            return not _is_null(val)
        if _is_null(val):
            return False
        if op == "eq":
            return val == self.value
        if op == "ne":
            return val != self.value
        if op in ("gt", "ge", "lt", "le"):
            lhs = _to_number(val)
            rhs = _to_number(self.value)
            if lhs is None or rhs is None:
                return False
            if op == "gt":
                return lhs > rhs
            if op == "ge":
                return lhs >= rhs
            if op == "lt":
                return lhs < rhs
            return lhs <= rhs
        if op == "in":
            return val in (self.value or ())
        if op == "not_in":
            return val not in (self.value or ())
        if op == "prefix":
            return str(val).startswith(str(self.value))
        if op == "contains":
            if isinstance(val, (list, tuple, set)):
                return self.value in val
            return str(self.value) in str(val)
        if op == "regex":
            return bool(re.search(str(self.value), str(val)))
        return False  # pragma: no cover

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion_id": self.criterion_id,
            "kind": self.kind,
            "field": self.field,
            "op": self.op,
            "value": list(self.value) if isinstance(self.value, (tuple, set)) else self.value,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CohortCriterion:
        return cls(
            criterion_id=str(data["criterion_id"]),
            kind=str(data["kind"]),
            field=str(data["field"]),
            op=str(data["op"]),
            value=data.get("value"),
            description=str(data.get("description", "")),
        )


@dataclass(frozen=True)
class AttritionStep:
    """Single step in a CONSORT-style cohort attrition funnel."""

    criterion_id: str
    kind: str
    description: str
    input_count: int
    removed_count: int
    remaining_count: int
    input_patient_count: int
    removed_patient_count: int
    remaining_patient_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion_id": self.criterion_id,
            "kind": self.kind,
            "description": self.description,
            "input_count": self.input_count,
            "removed_count": self.removed_count,
            "remaining_count": self.remaining_count,
            "input_patient_count": self.input_patient_count,
            "removed_patient_count": self.removed_patient_count,
            "remaining_patient_count": self.remaining_patient_count,
        }


@dataclass(frozen=True)
class CohortResult:
    """Deterministic cohort records plus CONSORT attrition funnel and digest."""

    cohort_id: str
    records: tuple[dict[str, Any], ...]
    initial_count: int
    final_count: int
    initial_patient_count: int
    final_patient_count: int
    attrition_funnel: tuple[AttritionStep, ...]
    cohort_digest: str
    rules_version: str = COHORT_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "cohort_id": self.cohort_id,
            "initial_count": self.initial_count,
            "final_count": self.final_count,
            "initial_patient_count": self.initial_patient_count,
            "final_patient_count": self.final_patient_count,
            "attrition_funnel": [s.to_dict() for s in self.attrition_funnel],
            "cohort_digest": self.cohort_digest,
            "rules_version": self.rules_version,
        }


def _unique_patients(rows: Sequence[Mapping[str, Any]], patient_field: str) -> int:
    return len({str(r[patient_field]).strip() for r in rows if not _is_null(r.get(patient_field))})


def build_cohort(
    records: Sequence[Mapping[str, Any]],
    criteria: Sequence[CohortCriterion | Mapping[str, Any]],
    *,
    cohort_id: str = "cohort-v1",
    patient_field: str = "patient_id",
) -> CohortResult:
    """Apply inclusion/exclusion criteria sequentially and produce a CONSORT attrition funnel."""
    if not isinstance(cohort_id, str) or not cohort_id.strip():
        raise ValueError("cohort_id is required")
    parsed_criteria = tuple(
        c if isinstance(c, CohortCriterion) else CohortCriterion.from_dict(c)
        for c in criteria
    )

    current = [dict(r) for r in records]
    initial_count = len(current)
    initial_patients = _unique_patients(current, patient_field)
    steps: list[AttritionStep] = []

    for crit in parsed_criteria:
        in_cnt = len(current)
        in_pat = _unique_patients(current, patient_field)
        if crit.kind == "include":
            kept = [row for row in current if crit.matches(row)]
        else:
            kept = [row for row in current if not crit.matches(row)]
        rem_cnt = len(kept)
        rem_pat = _unique_patients(kept, patient_field)
        steps.append(
            AttritionStep(
                criterion_id=crit.criterion_id,
                kind=crit.kind,
                description=crit.description,
                input_count=in_cnt,
                removed_count=in_cnt - rem_cnt,
                remaining_count=rem_cnt,
                input_patient_count=in_pat,
                removed_patient_count=in_pat - rem_pat,
                remaining_patient_count=rem_pat,
            )
        )
        current = kept

    digest = canonical_digest({
        "rules_version": COHORT_RULES_VERSION,
        "cohort_id": cohort_id.strip(),
        "criteria": [c.to_dict() for c in parsed_criteria],
        "attrition_funnel": [s.to_dict() for s in steps],
        "records_digest": canonical_digest(current),
    })
    return CohortResult(
        cohort_id=cohort_id.strip(),
        records=tuple(current),
        initial_count=initial_count,
        final_count=len(current),
        initial_patient_count=initial_patients,
        final_patient_count=_unique_patients(current, patient_field),
        attrition_funnel=tuple(steps),
        cohort_digest=digest,
    )


__all__ = [
    "AttritionStep",
    "COHORT_RULES_VERSION",
    "CohortCriterion",
    "CohortResult",
    "SUPPORTED_COHORT_OPS",
    "build_cohort",
]
