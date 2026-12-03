"""Pin QualityProfiler and the consistency rules to the UniCareOS SDK code they replace.

On 2026-11-10 the SDK ``unicare_sdk.data.observability`` QualityProfiler and
consistency_rules were moved here. The seeded corpus below (seed 20261110, 1,500
datasets: random rows, column specs, freshness, weights, consistency rules as dicts
or rule objects, golden records for accuracy, edge values that raise) was profiled
with ``profile`` and ``profile_async`` by the SDK implementation and by this package;
the outcome digests were identical and are pinned here. A later change that drifts
from those semantics fails.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import random
import re

from unicare_align import ColumnQualitySpec, ConsistencyRule, DatasetQualitySpec, QualityProfiler

SEED = 20261110
CASES = 1500
NOW = datetime(2026, 11, 10, tzinfo=timezone.utc)
# Computed from the UniCareOS SDK profiler and from this module on 2026-11-10 (identical).
PINNED_OUTCOME_DIGEST = "26b45670c0c2fa23eb0965c5be5d4849c0a35a9d5597bec37602befe5d07e2f4"

NAMES = ("id", "name", "age", "code", "score")
VALUES = (None, "", " ", 0, 1, 5.5, -3, 200, "42", "abc", "A1", "B22", "x", True, False, "Li Lei", " li lei ")
RARE = ([1], {"k": 1})
PATTERNS = (None, None, None, r"[A-Z]\d", r"\d+", r"[a-z ]+")
BOUNDS = (None, None, 0, 10, 100)
OPS = ("eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "not_null", "is_null", "matches")


def _value(rng):
    return rng.choice(RARE) if rng.random() < 0.02 else rng.choice(VALUES)


def _timestamp(rng):
    kind = rng.random()
    delta = timedelta(seconds=rng.choice((0, 30, 90, 3600, 86400, 200000, -60)))
    if kind < 0.3:
        return (NOW - delta).isoformat()
    if kind < 0.45:
        return (NOW - delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    if kind < 0.6:
        return (NOW - delta).replace(tzinfo=None).isoformat()
    if kind < 0.7:
        return NOW - delta
    if kind < 0.8:
        return (NOW - delta).replace(tzinfo=None)
    return rng.choice((None, "", "yesterday", 1731196800, "2026-13-01"))


def _predicate(rng):
    op = rng.choice(OPS) if rng.random() < 0.97 else "between"
    pred = {"field": rng.choice(NAMES + ("status",)), "op": op}
    if op in ("in", "not_in"):
        pred["value"] = rng.choice((["x", "A1", 1], "x", ("abc",), None))
    elif op == "matches":
        pred["value"] = r"(" if rng.random() < 0.05 else rng.choice((r"[A-Z]\d", r"\w+"))
    elif op not in ("not_null", "is_null"):
        pred["value"] = rng.choice((0, 10, "x", "42", None, 5.5))
    return pred


def dataset(rng):
    names = rng.sample(NAMES, rng.randint(0, len(NAMES)))
    rows = []
    for _ in range(rng.randint(0, 8)):
        row = {name: _value(rng) for name in rng.sample(NAMES, rng.randint(0, len(NAMES)))}
        if rng.random() < 0.6:
            row["at"] = _timestamp(rng)
        if rng.random() < 0.4:
            row["status"] = rng.choice(("discharged", "admitted", None))
        rows.append(row)
    columns = [{
        "name": name, "required": rng.random() < 0.4, "unique": rng.random() < 0.3,
        "min_value": rng.choice(BOUNDS), "max_value": rng.choice(BOUNDS),
        "pattern": r"(" if rng.random() < 0.01 else rng.choice(PATTERNS),
        "accuracy_ref_field": rng.choice((None, None, name, "full_name")),
    } for name in names]
    rules = []
    for _ in range(rng.choice((0, 0, 1, 2, 3))):
        rule = {"if": _predicate(rng), "then": _predicate(rng), "description": f"r{len(rules)}"}
        if rng.random() < 0.03:
            del rule["then"]
        rules.append(rule)
    if rules and rng.random() < 0.05:
        rules.append("not-a-rule")
    golden = {}
    for row in rows:
        key = row.get("id")
        if isinstance(key, (str, int, float, bool, type(None))) and rng.random() < 0.6:
            golden[key] = {"full_name": rng.choice(("li lei", "Han", None, "")),
                           **{n: _value(rng) for n in rng.sample(NAMES, 2)}}
    return {
        "rows": rows,
        "columns": columns,
        "freshness_column": rng.choice((None, "at", "at", "missing")),
        "freshness_threshold_seconds": rng.choice((None, 0, -1, 60, 3600, 86400)),
        "weights": rng.choice((None, None, {"completeness": 2.0}, {"range": 0.0, "pattern": 0.0}, {})),
        "entity_type": rng.choice((None, "provider", "provider")),
        "rules": rules,
        "rules_as_objects": rng.random() < 0.3,
        "golden": golden,
        "tenant_id": rng.choice(("T-1", "T-1", None)),
    }


def corpus():
    rng = random.Random(SEED)
    return [dataset(rng) for _ in range(CASES)]


class GoldenProvider:
    def __init__(self, golden):
        self.golden = golden

    async def resolve(self, tenant_id, entity_type, row):
        return self.golden.get(row.get("id"))


def build_spec(case, column_cls, spec_cls, rule_from_dict):
    rules = case["rules"]
    if case["rules_as_objects"]:
        rules = [rule_from_dict(r) if isinstance(r, dict) and "then" in r else r for r in rules]
    return spec_cls(
        columns=tuple(column_cls(**c) for c in case["columns"]),
        freshness_column=case["freshness_column"],
        freshness_threshold_seconds=case["freshness_threshold_seconds"],
        weights=case["weights"],
        entity_type=case["entity_type"],
        consistency_rules=tuple(rules),
    )


def _result(result):
    return [result.row_count, result.overall_score, dict(result.dimensions),
            [[d.dimension, d.score, d.evaluated, d.passed, d.details] for d in result.breakdown]]


def _exc_name(exc: Exception) -> str:
    # Python 3.13 renamed re.error to re.PatternError (keeping re.error as an alias).
    return "error" if isinstance(exc, re.error) else type(exc).__name__


def case_outcome(case, profiler, column_cls, spec_cls, rule_from_dict):
    out = []
    try:
        spec = build_spec(case, column_cls, spec_cls, rule_from_dict)
    except Exception as exc:  # noqa: BLE001 — construction errors are outcomes too
        return [["raise", _exc_name(exc)]]
    try:
        out.append(["ok", _result(profiler.profile(case["rows"], spec, now=NOW))])
    except Exception as exc:  # noqa: BLE001
        out.append(["raise", _exc_name(exc)])
    try:
        result = asyncio.run(profiler.profile_async(case["rows"], spec, now=NOW,
                                                    accuracy_provider=GoldenProvider(case["golden"]),
                                                    tenant_id=case["tenant_id"]))
        out.append(["ok", _result(result)])
    except Exception as exc:  # noqa: BLE001
        out.append(["raise", _exc_name(exc)])
    return out


def outcome_digest(profiler=None, column_cls=ColumnQualitySpec, spec_cls=DatasetQualitySpec,
                   rule_from_dict=ConsistencyRule.from_dict) -> tuple[int, str]:
    profiler = profiler or QualityProfiler()
    cases = corpus()
    outcomes = [case_outcome(case, profiler, column_cls, spec_cls, rule_from_dict) for case in cases]
    payload = json.dumps(outcomes, sort_keys=True, ensure_ascii=True, default=str)
    return len(cases), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_sdk_equivalent():
    count, digest = outcome_digest()
    assert count == 1500
    assert digest == PINNED_OUTCOME_DIGEST
