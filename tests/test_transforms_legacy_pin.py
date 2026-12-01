"""Pin unicare-align transforms to the removed legacy TransformOperator behaviour.

The corpus below is generated exactly as in UniCareOS
scripts/verify_data_engine_transforms.py (seed 20261108, 3,000 random cases plus
the hand-written edges). On 2026-11-08 that script found zero mismatches between
the legacy operator and this module on the corpus; the legacy code was then
deleted. The digest of this module's outcomes on the same corpus is pinned here,
so a later change that drifts from the legacy-compatible profile fails loudly.
"""

from __future__ import annotations

from hashlib import sha256
import json
import random

from unicare_align import transforms as portable

SEED = 20261108
RANDOM_CASES = 3000
TYPES = ["string", "int64", "int32", "float64", "float32", "bool", "timestamp"]
FUNCS = [None, "uppercase", "lowercase", "trim", "to_int", "to_float", "to_timestamp", "double", "missing"]
CUSTOM = {"double": lambda v: v * 2}
VALUES = [None, 0, 1, -7, 2.5, "0", "12", "3.5", "abc", "", "  Pad  ", "true", "false", "2026-11-08",
          "2026-11-08 09:30:00", "2026/11/08 09:30:00", "08.11.2026", True, False, [1], {"x": 1}]
# Computed from both the legacy operator and this module on 2026-11-08 (identical).
PINNED_OUTCOME_DIGEST = "dc907ea1664d19def83accaf6a8dbcdeb05f0a98bebc2d003439fd1b519f1aa8"


def edge_cases():
    yield {"patient": {"id": 1001}, "dx": {"code": "c50.9"}}, [
        ("patient.id", "patient_id", "string", True, None, None),
        ("dx.code", "dx", "string", True, None, "uppercase")]
    yield {}, [("a.b", "x", "int64", True, None, None)]
    yield {}, [("a", "x", "int64", True, 5, None)]
    yield {"a": "x"}, [("a", "x", "string", True, None, "missing")]
    yield {"a": {"b": None}}, [("a.b.c", "x", "string", False, None, None)]
    yield {"a": "abc"}, [("a", "x", "float64", True, None, None)]
    yield {"f": "false", "s": ""}, [("f", "f", "bool", True, None, None), ("s", "s", "string", True, None, "uppercase")]
    yield {"t": "08.11.2026"}, [("t", "t", "timestamp", True, None, None)]
    yield {"n": [1]}, [("n", "n", "int64", True, None, None)]


def random_cases(rng: random.Random):
    for _ in range(RANDOM_CASES):
        record = {k: rng.choice(VALUES) for k in rng.sample(["a", "b", "c"], rng.randint(0, 3))}
        if rng.random() < 0.4:
            record["n"] = {"x": rng.choice(VALUES), "y": {"z": rng.choice(VALUES)}}
        rules = []
        for _ in range(rng.randint(1, 4)):
            rules.append((rng.choice(["a", "b", "c", "n.x", "n.y.z", "n.q", "zz"]), f"t{len(rules)}",
                          rng.choice(TYPES), rng.random() < 0.5, rng.choice([None, None, 0, "d", "2026-01-01"]),
                          rng.choice(FUNCS)))
        yield record, rules


def _outcome(record, rules):
    try:
        return ["ok", portable.apply_transform_rules(record, [portable.TransformRule(*r) for r in rules],
                                                     transforms=CUSTOM, profile="unicareos-transform-v1")]
    except Exception as exc:  # noqa: BLE001 — the legacy comparison matched exceptions too
        return ["raise", f"{type(exc).__name__}: {exc}"]


def outcome_digest() -> tuple[int, str]:
    corpus = list(edge_cases()) + list(random_cases(random.Random(SEED)))
    outcomes = [_outcome(record, rules) for record, rules in corpus]
    payload = json.dumps(outcomes, sort_keys=True, ensure_ascii=True, default=str)
    return len(corpus), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_legacy_equivalent():
    count, digest = outcome_digest()
    assert count == 3009
    assert digest == PINNED_OUTCOME_DIGEST
