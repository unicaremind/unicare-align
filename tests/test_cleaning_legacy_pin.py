"""Pin unicare-align cleaning (unicareos-cleaning-v1) to the removed UniCareOS cleaning stages.

The corpus is generated exactly as in UniCareOS scripts/verify_data_engine_cleaning.py
(seed 20261108, 3,000 random records plus the hand-written edges; freshness on a
pinned clock). That script found zero mismatches against the legacy promotion
cleaning_handler; on 2026-11-10 the digest of their outcomes on this corpus was
computed from the legacy code and from this module (identical) and the legacy
stages were deleted. A later change that drifts from the profile fails here.
"""

from __future__ import annotations

from hashlib import sha256
import json
import random
from types import SimpleNamespace

from unicare_align import cleaning

SEED = 20261108
RANDOM_CASES = 3000
PINNED_NOW = 1_794_000_000.0
# Computed from the legacy cleaning_handler and from this module on 2026-11-10 (identical).
PINNED_OUTCOME_DIGEST = "16c0d6f2dd1ef170bd49495cc2eac0de4e0bb5c24a62045349ab92945d958655"

PATTERNS = [r"^[A-Z]\d{2}", r"^\d+$", r"^$", r".*", r"^P\d{3}$", r"[a-z]"]


def _value(rng: random.Random):
    return rng.choice([
        None, 0, 1, 42, -3, 2.5, "0", "1", "42", "4.2", "yes", "no", "TRUE", "abc",
        "  padded  ", "", " ", "P001", "A10", "患者", True, False, [1, 2], {"k": "v"},
    ])


def edge_cases():
    yield {}, {}
    yield {"a": None}, {}
    yield {"a": " x ", "b": None}, {"null_defaults": {"b": "d"}}
    yield {"age": "42", "w": "x", "f": "YES", "c": 7}, {"schema": {"age": "int", "w": "float", "f": "bool", "c": "str"}}
    yield {"a": 1}, {"schema": {"a": "int", "z": "decimal"}}
    yield {"records": [{"id": 1}, {"id": 1}, {"id": 2}]}, {"dedup_keys": ["id"]}
    yield {"records": [{"a": 1, "b": 2}, {"b": 2, "a": 1}]}, {}
    yield {"records": "not-a-list"}, {"dedup_keys": ["id"]}
    yield {"site": "A"}, {"enrichments": {"site": "B", "region": "N"}}
    yield {"icd": "X99", "n": 5}, {"semantic_rules": {"icd": r"^[A-Z]\d{2}\.\d$", "n": r"^\d$", "m": r".*"}}
    yield {"a": None, "b": None, "c": 1}, {}
    yield {"l": [1], "d": {}, "x": None}, {}
    yield {"a": 1}, {"schema": None}            # legacy raises AttributeError
    yield {"records": [1, 2]}, {"dedup_keys": ["id"]}  # legacy raises AttributeError


def random_cases(rng: random.Random):
    for _ in range(RANDOM_CASES):
        keys = rng.sample(["a", "b", "c", "d", "e", "id", "code"], rng.randint(0, 6))
        data = {k: _value(rng) for k in keys}
        if rng.random() < 0.3:
            data["records"] = [
                {"id": rng.randint(1, 3), "v": rng.choice(["x", "y"])} for _ in range(rng.randint(0, 5))
            ]
        ctx = {}
        if rng.random() < 0.6:
            ctx["schema"] = {k: rng.choice(["int", "float", "bool", "str", "date"])
                             for k in rng.sample(keys + ["zz"], rng.randint(0, len(keys) + 1))}
        if rng.random() < 0.4:
            ctx["null_defaults"] = {k: rng.choice([0, "", "n/a"]) for k in rng.sample(keys, rng.randint(0, len(keys)))}
        if rng.random() < 0.4:
            ctx["dedup_keys"] = rng.sample(["id", "v", "missing"], rng.randint(0, 2))
        if rng.random() < 0.3:
            ctx["enrichments"] = {rng.choice(["site", "a"]): rng.choice([1, "z"])}
        if rng.random() < 0.4:
            ctx["semantic_rules"] = {k: rng.choice(PATTERNS) for k in rng.sample(keys + ["zz"], rng.randint(0, min(2, len(keys) + 1)))}
        if rng.random() < 0.4:
            ctx["range_rules"] = {k: (rng.randint(-5, 5), rng.randint(5, 50)) for k in rng.sample(keys, rng.randint(0, len(keys)))}
        if rng.random() < 0.4:
            ctx["pattern_rules"] = {k: rng.choice(PATTERNS) for k in rng.sample(keys, rng.randint(0, len(keys)))}
        if rng.random() < 0.3:
            ctx["freshness_threshold_seconds"] = rng.choice([1, 60, 3600])
            if rng.random() < 0.7:
                ctx["last_modified_epoch"] = PINNED_NOW - rng.choice([0, 30, 120, 7200])
        yield data, ctx


ALIGN = SimpleNamespace(
    clean=lambda data, ctx: cleaning.clean_record(data, ctx, profile="unicareos-cleaning-v1"),
    quality=lambda data, ctx: cleaning.evaluate_record_quality(data, ctx, now_epoch=PINNED_NOW, profile="unicareos-cleaning-v1"),
    mapping=lambda data, mappings: cleaning.apply_field_mappings(data, mappings),
)


def _call(fn, *args):
    try:
        return ["ok", fn(*args)]
    except Exception as exc:  # noqa: BLE001 — exception types were compared too
        return ["raise", type(exc).__name__]


def case_outcome(impl, data, ctx):
    clean = _call(impl.clean, data, ctx)
    if clean[0] == "ok":
        r = clean[1]
        clean = ["ok", [r.passed, r.cleaned_data, r.quality_score, list(r.stages_completed), list(r.warnings)]]
    mappings = [{"source_field": k, "target_field": f"t_{k}", "decision_status": s}
                for k, s in zip(sorted(data)[:3], ["ACTIVE", "PROPOSED", "ACTIVE"])]
    return [clean, _call(impl.quality, data, ctx), _call(impl.mapping, data, mappings)]


def corpus():
    return list(edge_cases()) + list(random_cases(random.Random(SEED)))


def outcome_digest(impl=ALIGN) -> tuple[int, str]:
    cases = corpus()
    outcomes = [case_outcome(impl, data, ctx) for data, ctx in cases]
    payload = json.dumps(outcomes, sort_keys=True, ensure_ascii=True, default=str)
    return len(cases), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_legacy_equivalent():
    count, digest = outcome_digest()
    assert count == 3014
    assert digest == PINNED_OUTCOME_DIGEST
