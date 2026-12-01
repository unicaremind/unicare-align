"""Consistency rules: declarative cross-field implications, evaluated per row.

A rule is ``if <predicate> then <predicate>``. A row that does not meet the ``if``
predicate is not applicable (excluded from the denominator); a row that meets it
but fails ``then`` is a violation. Rules are JSON-friendly::

    {"if": {"field": "status", "op": "eq", "value": "discharged"},
     "then": {"field": "discharge_date", "op": "not_null"}}

Operators: ``eq``, ``ne``, ``gt``, ``gte``, ``lt``, ``lte`` (numeric when both sides
coerce to float, else string), ``in``, ``not_in`` (membership in a list),
``not_null``, ``is_null`` (null or blank), ``matches`` (regex fullmatch).

Ported from the UniCareOS SDK ``consistency_rules`` (identical results, pinned in
tests/test_quality_legacy_pin.py). The evaluators read ``field``/``op``/``value`` and
``if_pred``/``then_pred``/``description`` attributes, so a host may pass its own rule
objects with those attributes.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class FieldPredicate:
    """A single-field condition."""

    field: str
    op: str
    value: Any = None  # not needed for not_null / is_null

    def evaluate(self, row: Mapping[str, Any]) -> bool:
        return evaluate_predicate(self, row)


@dataclass(frozen=True)
class ConsistencyRule:
    """``if`` -> ``then`` per-row implication."""

    if_pred: FieldPredicate
    then_pred: FieldPredicate
    description: str = ""

    def evaluate(self, row: Mapping[str, Any]) -> bool | None:
        """True (consistent), False (violation) or None (not applicable)."""
        return evaluate_rule(self, row)

    @staticmethod
    def from_dict(doc: Mapping[str, Any]) -> "ConsistencyRule":
        if_raw = doc.get("if")
        then_raw = doc.get("then")
        if not isinstance(if_raw, Mapping) or not isinstance(then_raw, Mapping):
            raise ValueError("consistency rule must have 'if' and 'then' mappings")
        return ConsistencyRule(
            if_pred=_pred_from_dict(if_raw),
            then_pred=_pred_from_dict(then_raw),
            description=str(doc.get("description", "")),
        )


def evaluate_predicate(predicate: Any, row: Mapping[str, Any]) -> bool:
    """Evaluate an object with ``field``, ``op`` and ``value`` against ``row``."""
    return _eval_op(predicate.op, row.get(predicate.field), predicate.value)


def evaluate_rule(rule: Any, row: Mapping[str, Any]) -> bool | None:
    """Evaluate an object with ``if_pred`` and ``then_pred`` against ``row``."""
    if not evaluate_predicate(rule.if_pred, row):
        return None
    return evaluate_predicate(rule.then_pred, row)


def evaluate_consistency(rows: Sequence[Mapping[str, Any]], rules: Sequence[Any]) -> dict[str, Any]:
    """Evaluate every rule on every row.

    Returns ``{"score", "evaluated", "passed", "per_rule": [{description, evaluated,
    passed, score}]}``; with nothing applicable the score is 1.0.
    """
    total_eval = 0
    total_pass = 0
    per_rule: list[dict[str, Any]] = []
    for rule in rules:
        rule_eval = 0
        rule_pass = 0
        for row in rows:
            result = evaluate_rule(rule, row)
            if result is None:
                continue
            rule_eval += 1
            if result:
                rule_pass += 1
        total_eval += rule_eval
        total_pass += rule_pass
        per_rule.append({
            "description": rule.description,
            "evaluated": rule_eval,
            "passed": rule_pass,
            "score": (rule_pass / rule_eval) if rule_eval else 1.0,
        })
    return {
        "score": (total_pass / total_eval) if total_eval else 1.0,
        "evaluated": total_eval,
        "passed": total_pass,
        "per_rule": per_rule,
    }


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _coerce(a: Any, b: Any):
    """Numeric comparison when both sides coerce to float, else string."""
    try:
        return float(a), float(b)
    except (TypeError, ValueError):
        return str(a) if a is not None else "", str(b) if b is not None else ""


def _eval_op(op: str, raw: Any, expected: Any) -> bool:
    if op == "not_null":
        return not _is_null(raw)
    if op == "is_null":
        return _is_null(raw)
    if op == "eq":
        a, b = _coerce(raw, expected)
        return a == b
    if op == "ne":
        a, b = _coerce(raw, expected)
        return a != b
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _coerce(raw, expected)
        if op == "gt":
            return a > b
        if op == "gte":
            return a >= b
        if op == "lt":
            return a < b
        return a <= b
    if op == "in":
        return raw in (expected if isinstance(expected, (list, tuple, set)) else [])
    if op == "not_in":
        return raw not in (expected if isinstance(expected, (list, tuple, set)) else [])
    if op == "matches":
        if _is_null(raw):
            return False
        return bool(re.fullmatch(str(expected), str(raw)))
    raise ValueError(f"unsupported consistency op: {op!r}")


def _pred_from_dict(doc: Mapping[str, Any]) -> FieldPredicate:
    field = doc.get("field")
    op = doc.get("op")
    if not field or not op:
        raise ValueError("predicate requires 'field' and 'op'")
    return FieldPredicate(field=str(field), op=str(op), value=doc.get("value"))
