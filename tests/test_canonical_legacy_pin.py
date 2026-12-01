"""Pin: ``canonical.CanonicalTransformer`` == the host transformer it replaces.

``LEGACY_DIGEST`` was produced on 2026-11-11 by the host's (unicareos) legacy
``CanonicalTransformer`` running this contract over this corpus, with its
primary-key and qualifier-column tables set to ``PRIMARY_KEYS`` and
``QUALIFIER_COLUMNS``; this engine yields the same digest. The contract and rows
are synthetic: no NHSA or patient data. Custom verbs are host-specific and are not
pinned here (see ``test_canonical.py``).

Outcomes are the full result (rows, fields, confidence, lineage, links) or the
exception class; ``ValueError`` subclasses count as ``ValueError`` because the host
validates tenants with its own subclass.
"""

from __future__ import annotations

from dataclasses import asdict
import datetime as dt
from decimal import Decimal
from hashlib import sha256
import itertools
import json
import random

from unicare_align.canonical import CanonicalTransformer, DirectKey, HashKey

LEGACY_DIGEST = "43dd84ff8f7befa087ec1fd20b29321183af30c049aa8eeba915ccbcae05563a"

REGISTRY = {"registry_version": "r9", "version": "2020-2026", "tables": [
    {"table_label": "就诊", "table": "visit", "business_key": ["visit_no"]},
    {"table_label": "费用", "table": "charge", "primary_key": ["rid", "charge_no"]},
    {"table_label": "机构", "table": "clinic"},
    {"table_label": "异地费用", "table": "remote_charge", "primary_key": ["charge_no"]},
    {"table_label": "备注", "table": "note"},
]}
SCHEMA = {"entities": [{"entity": "encounter", "primary_id": "encounter_id"}, {"entity": "charge"},
                       {"entity": "organization", "primary_id": "org_id"}, {"entity": "person"}]}
EXTENSION = {"entities": [{"entity": "memo", "primary_id": "memo_id"}]}


def _rule(rule_id, table, field, entity, target, transform=None, **extra):
    rule = {"rule_id": rule_id, "source": {"table": table, "field": field},
            "target": {"entity": entity, "field": target}, **extra}
    if transform is not None:
        rule["transform"] = transform
    return rule


MAPPING = {"version": "m9", "table_qualifiers": {
    "就诊": {"is_remote": False, "visit_class": "clinic"},
    "异地费用": {"is_remote": True, "settle_scope": "cross"},
}, "mappings": [
    _rule("E1", "就诊", "visit_no", "encounter", "encounter_id", "hash:tenant+visit_no", sensitivity="PSEUDO_ID",
          confidence="high"),
    _rule("E2", "就诊", "start", "encounter", "started_at", "datetime"),
    _rule("E3", "就诊", "birth", "encounter", "birth_date", "date"),
    _rule("E4", "就诊", "sex", "encounter", "gender", "normalize_sex"),
    _rule("E5", "就诊", "dx", "encounter", "dx", "code_normalize:ICD-10", confidence="medium"),
    _rule("E6", "就诊", "op", "encounter", "op", "code_normalize:ICD-9-CM-3"),
    _rule("E7", "就诊", "days", "encounter", "days", "int"),
    _rule("E8", "就诊", "flag", "encounter", "is_emergency", "flag_to_bool"),
    _rule("E9", "就诊", "x", "encounter", "x", "direct", decision_status="PROPOSED"),
    _rule("E10", "就诊", "y", "encounter", "y", "direct", decision_status="DEPRECATED"),
    _rule("E11", "就诊", "person_no", "person", "person_id", "hash:tenant+person_no"),
    _rule("E12", "就诊", "name", "person", "name"),
    _rule("C1", "费用", "amt", "charge", "amount", "decimal"),
    _rule("C2", "费用", "fee_a|fee_b|fee_c", "charge", "breakdown", "json_collect"),
    _rule("C3", "费用", "type", "charge", "type", "codebook:fee_type"),
    _rule("C4", "费用", "unit", "charge", "unit", "codebook:unit_book"),
    _rule("C5", "费用", "level", "charge", "level", "codebook:missing_book"),
    _rule("C6", "费用", "charge_no", "charge", "line", "hashkey:charge_no+amt"),
    _rule("C7", "费用", "visit_no", "charge", "encounter_id", "hash:tenant+visit_no"),
    _rule("R1", "异地费用", "amt", "charge", "amount", "decimal"),
    _rule("R2", "异地费用", "charge_no", "charge", "source_no", "direct", decision_status="ACTIVE"),
    _rule("O1", "机构", "name", "organization", "name"),
    _rule("O2", "机构", "level", "organization", "level", "int"),
    _rule("N1", "备注", "text", "memo", "text"),
    _rule("N2", "备注", "memo_no", "memo", "memo_id", "hash:tenant+memo_no"),
]}
CODE_MAP = {("ICD-10", "A01"): "A01.000", ("ICD-10", "B20.1"): "B20.100", ("ICD-9-CM-3", "11"): "11.0"}
CODEBOOKS = {"费用": {"fee_type": {"01": "drug", "02": "exam"}, "unit_book": {}}}
PRIMARY_KEYS = {("charge", None): HashKey(("rid", "charge_no")), ("charge", "异地费用"): HashKey(("charge_no",)),
                ("organization", "机构"): DirectKey("code"), ("person", None): HashKey(("person_no",))}
QUALIFIER_COLUMNS = {"is_remote": "is_cross_region"}
SOURCE_SYSTEM = "demo_source"

POOL = [None, "", " ", "0", "1", "2", "9", "Y", "男", "女", "A01", " a01 ", "B20.1", "11", "Z99", "01", "02", "03",
        "12.50", "-3.1", "1e3", "NaN", "8", "8.00", "8.5", "x", "2024-02-29", "2024/02/29", "20240229",
        "2024-02-30", "2024-03-01 08:30:00", "2024-03-01T08:30:00", "2024-03-01 08:30", "2024-03-01",
        "abc", 0, 1, 7, -2, 3.0, 2.5, Decimal("4.20"), dt.date(2023, 12, 31), dt.datetime(2024, 1, 2, 3, 4, 5),
        True, False]
FIELDS = {
    "visit": ["visit_no", "start", "birth", "sex", "dx", "op", "days", "flag", "x", "y", "person_no", "name", "extra"],
    "charge": ["rid", "charge_no", "amt", "fee_a", "fee_b", "fee_c", "type", "unit", "level", "visit_no"],
    "clinic": ["code", "name", "level"],
    "remote_charge": ["charge_no", "amt"],
    "note": ["memo_no", "text"],
}
TENANTS = ["T-1", " t-2 ", "", None, "  "]


def corpus():
    rng = random.Random(20261111)
    tables = [(t["table_label"], t["table"]) for t in REGISTRY["tables"]] + [("没有", "missing")]
    for (label, en), tenant in itertools.product(tables, TENANTS):
        fields = FIELDS.get(en, ["a"])
        for name in (label, en):
            yield tenant, name, {}
            yield tenant, name, {f: f"{f}-1" for f in fields}
    for _ in range(3000):
        label, en = rng.choice(tables)
        fields = FIELDS.get(en, ["a"])
        row = {f: rng.choice(POOL) for f in fields if rng.random() < 0.85}
        yield rng.choice(TENANTS), rng.choice((label, en)), row


def outcomes(transformer):
    out = []
    for tenant, table, row in corpus():
        try:
            out.append(["ok", asdict(transformer.transform_row(tenant_id=tenant, source_table=table, row=dict(row)))])
        except Exception as exc:  # noqa: BLE001 — the exception class is the outcome
            out.append(["raise", "ValueError" if isinstance(exc, ValueError) else type(exc).__name__])
    return out


def plans(transformer):
    return [[p.entity, p.source_table_label, p.source_table_en, [list(asdict(r).values()) for r in p.rules],
             p.qualifiers, transformer.has_primary_key_source_for_plan(p)] for p in transformer.list_plans()]


def digest(transformer) -> str:
    payload = {"versions": [transformer.mapping_version, transformer.registry_version],
               "plans": plans(transformer), "outcomes": outcomes(transformer)}
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def make():
    return CanonicalTransformer(
        mapping=MAPPING, registry=REGISTRY, canonical_schema=SCHEMA, code_map=CODE_MAP, source_system=SOURCE_SYSTEM,
        codebooks=CODEBOOKS, schema_extension=EXTENSION, primary_keys=PRIMARY_KEYS,
        qualifier_columns=QUALIFIER_COLUMNS)


def test_matches_legacy_pin():
    assert digest(make()) == LEGACY_DIGEST


def test_corpus_exercises_every_outcome():
    kinds = {o[0] if o[0] == "ok" else o[1] for o in outcomes(make())}
    assert {"ok", "ValueError"} <= kinds
    assert len(kinds) >= 3, kinds
