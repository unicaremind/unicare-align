"""Pin unicare-align parsing (unicareos-standardization-v1) to the removed UniCareOS helpers.

The corpus is generated exactly as in UniCareOS scripts/verify_data_engine_parsing.py
(seed 20261108, 2,000 random inputs plus the hand-written edges, each with targets
fhir/json/csv). That script found zero mismatches against the legacy
StandardizationWorkflow helpers; on 2026-11-10 the digest of their outcomes on this
corpus was computed from the legacy code and from this module (identical) and the
legacy helpers were deleted. A later change that drifts from the legacy-compatible
profile fails here.
"""

from __future__ import annotations

from hashlib import sha256
import json
import random
from types import SimpleNamespace

from unicare_align import parsing

SEED = 20261108
RANDOM_CASES = 2000
TARGETS = ("fhir", "json", "csv")
# Computed from the legacy helpers and from this module on 2026-11-10 (identical).
PINNED_OUTCOME_DIGEST = "4912422e63d7d7e0b44dd902d2a2d9a1bbca22e2e742bb6de86f07783bb1e3ea"

ADT = "\r".join([
    "MSH|^~\\&|HIS|H1|UNICARE|U1|202611081200||ADT^A01|MSG001|P|2.5",
    "PID|1||P001||Zhang^San||19800102|M",
    "PV1|1|I|W1^101^1||||||||||||||||V0001",
    "OBX|1|NM|8867-4^Heart rate^LN||72|/min",
    "OBX|2|ST|^Note||stable|",
])
ALPHABET = "AZaz09^~\\&| .-_患者\t"


def edge_inputs():
    yield "auto", ADT
    yield "hl7", ADT.replace("\r", "\n")
    yield "auto", ADT.replace("\r", "\r\n") + "\r\n\r\n"
    yield "auto", "MSH|^~\\&"
    yield "auto", "MSH|^~\\&\rPID|1||||Li\rOBX|1|ST|||x|"
    yield "HL7".lower(), "PID|1||P9||^Only||x|F\r|empty-name\r  \rZZZ"
    yield "auto", "a,b\n1,2\n3,4"
    yield "csv", 'a,"b,c"\n1,"2,3"\n4'
    yield "csv", "a\n1,2"
    yield "csv", ""
    yield "csv", "a, b ,c\r\n 1 , 2,\"3 \"\r\n\r\n4,,"
    yield "csv", '\ufeffid,note\n1,"line one\nline two"\n2," quoted ""x"" "'
    yield "auto", '{"records": [{"x": 1}, 2]}'
    yield "auto", "[{\"lab_code\": \"GLU\", \"value\": 5.4}, {\"lab_loinc\": \"2345-7\", \"result\": 0}]"
    yield "json", {"patient": "p"}
    yield "auto", [{"a": 1}, "skip"]
    yield "auto", "plain text"
    yield "auto", "{not json"
    yield "xml", "<a/>"
    yield "auto", None
    yield "auto", 42


def _random_hl7(rng: random.Random) -> str:
    segments = []
    if rng.random() < 0.9:
        segments.append("MSH|^~\\&|S|F|R|F|20261108||" + rng.choice(["ADT^A01", "ORU^R01", "", "ADT"]) + "|C1|P|2.5")
    for name in rng.choices(["PID", "PV1", "OBX", "NTE", ""], k=rng.randint(0, 6)):
        fields = ["".join(rng.choices(ALPHABET, k=rng.randint(0, 6))) for _ in range(rng.randint(0, 22))]
        segments.append("|".join([name] + fields))
    return rng.choice(["\r", "\n", "\r\n"]).join(segments)


def random_inputs(rng: random.Random):
    for _ in range(RANDOM_CASES):
        kind = rng.random()
        if kind < 0.6:
            yield rng.choice(["auto", "hl7", ""]), _random_hl7(rng)
        elif kind < 0.8:
            header = rng.sample(["a", "b", "lab_code", "value"], rng.randint(1, 4))
            cells = [1, "x", "", " y ", "a b", '"q"', '"y,z"', '" padded "', "患者"]
            rows = [",".join(str(rng.choice(cells)) for _ in header) for _ in range(rng.randint(0, 4))]
            yield rng.choice(["auto", "csv"]), rng.choice(["\n", "\r\n"]).join([",".join(header)] + rows)
        else:
            records = [{rng.choice(["lab_code", "lab_loinc", "value", "result", "x"]): rng.choice([0, 1, "", "v", None])}
                       for _ in range(rng.randint(0, 3))]
            payload = rng.choice([records, {"records": records}, records[0] if records else {}, "x"])
            yield rng.choice(["auto", "json"]), (json.dumps(payload) if rng.random() < 0.5 else payload)


ALIGN = SimpleNamespace(
    detect=parsing.detect_format,
    parse=parsing.parse_payload,
    validate=parsing.validate_parsed,
    transform=lambda sf, tf, pd: parsing.transform_to_target(sf, tf, pd, profile="unicareos-standardization-v1"),
    validate_resource=parsing.validate_fhir_structure,
    parse_hl7=parsing.parse_hl7v2,
    hl7_to_fhir=lambda hl7: parsing.hl7v2_to_fhir(hl7, profile="unicareos-standardization-v1"),
)


def _call(fn, *args):
    try:
        return ["ok", fn(*args)]
    except Exception as exc:  # noqa: BLE001 — exception types were compared too
        return ["raise", type(exc).__name__]


def case_outcome(impl, source_format, input_data, target):
    fmt = str(source_format or "auto").strip().lower()
    detected = impl.detect(fmt, input_data)
    out = [detected]
    parsed = _call(impl.parse, detected, input_data)
    out.append(parsed)
    if parsed[0] == "ok":
        parsed_data = parsed[1][0]
        out.append(impl.validate(detected, parsed_data))
        transformed = _call(impl.transform, detected, target, parsed_data)
        out.append(transformed)
        if transformed[0] == "ok" and isinstance(transformed[1], list):
            out.append([impl.validate_resource(r) for r in transformed[1] if isinstance(r, dict)])
    if detected == "hl7":
        hl7 = impl.parse_hl7(str(input_data or ""))
        out.append(hl7)
        out.append(impl.hl7_to_fhir(hl7))
    return out


def corpus():
    inputs = list(edge_inputs()) + list(random_inputs(random.Random(SEED)))
    return [(fmt, data, target) for fmt, data in inputs for target in TARGETS]


def outcome_digest(impl=ALIGN) -> tuple[int, str]:
    cases = corpus()
    outcomes = [case_outcome(impl, *case) for case in cases]
    # Not sort_keys: ragged CSV rows carry a None key next to str keys. Key order is
    # therefore part of the pin, which is stricter, not looser.
    payload = json.dumps(outcomes, ensure_ascii=True, default=str)
    return len(cases), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_legacy_equivalent():
    count, digest = outcome_digest()
    assert count == 6063
    assert digest == PINNED_OUTCOME_DIGEST
