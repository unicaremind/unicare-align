"""CanonicalTransformer: contract-driven source -> canonical rows, lineage and links."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from unicare_align.canonical import (
    CanonicalTransformer,
    DirectKey,
    EntityRows,
    HashKey,
    surrogate_key,
)

REGISTRY = {"registry_version": "r1", "version": "2020-2025", "tables": [
    {"table_label": "就诊", "table": "visit", "business_key": ["visit_no"]},
    {"table_label": "费用", "table": "charge", "primary_key": ["rid", "charge_no"]},
    {"table_label": "机构", "table": "clinic"},
]}
SCHEMA = {"entities": [{"entity": "encounter", "primary_id": "encounter_id"}, {"entity": "charge"},
                       {"entity": "organization", "primary_id": "org_id"}]}
MAPPING = {"version": "m1", "table_qualifiers": {"就诊": {"is_remote": True, "visit_class": "clinic"}}, "mappings": [
    {"rule_id": "E1", "source": {"table": "就诊", "field": "visit_no"}, "target": {"entity": "encounter", "field": "encounter_id"},
     "transform": "hash:tenant+visit_no", "sensitivity": "PSEUDO_ID", "confidence": "high"},
    {"rule_id": "E2", "source": {"table": "就诊", "field": "start"}, "target": {"entity": "encounter", "field": "started_at"},
     "transform": "datetime"},
    {"rule_id": "E3", "source": {"table": "就诊", "field": "sex"}, "target": {"entity": "encounter", "field": "gender"},
     "transform": "normalize_sex"},
    {"rule_id": "E4", "source": {"table": "就诊", "field": "dx"}, "target": {"entity": "encounter", "field": "dx"},
     "transform": "code_normalize:ICD-10"},
    {"rule_id": "E5", "source": {"table": "就诊", "field": "kind"}, "target": {"entity": "encounter", "field": "kind"},
     "transform": "visit_kind"},
    {"rule_id": "E6", "source": {"table": "就诊", "field": "days"}, "target": {"entity": "encounter", "field": "days"},
     "transform": "int"},
    {"rule_id": "E7", "source": {"table": "就诊", "field": "x"}, "target": {"entity": "encounter", "field": "x"},
     "transform": "direct", "decision_status": "PROPOSED"},
    {"rule_id": "C1", "source": {"table": "费用", "field": "amt"}, "target": {"entity": "charge", "field": "amount"},
     "transform": "decimal"},
    {"rule_id": "C2", "source": {"table": "费用", "field": "fee_a|fee_b"}, "target": {"entity": "charge", "field": "breakdown"},
     "transform": "json_collect"},
    {"rule_id": "C3", "source": {"table": "费用", "field": "type"}, "target": {"entity": "charge", "field": "type"},
     "transform": "codebook:fee_type"},
    {"rule_id": "C4", "source": {"table": "费用", "field": "charge_no"}, "target": {"entity": "charge", "field": "line"},
     "transform": "hashkey:charge_no+amt"},
    {"rule_id": "O1", "source": {"table": "机构", "field": "name"}, "target": {"entity": "organization", "field": "name"}},
]}


def make(**kw):
    return CanonicalTransformer(
        mapping=MAPPING, registry=REGISTRY, canonical_schema=SCHEMA, source_system="demo",
        code_map={("ICD-10", "A01"): "A01.0"}, codebooks={"费用": {"fee_type": {"01": "drug"}}},
        primary_keys={("charge", None): HashKey(("charge_no",)), ("organization", "机构"): DirectKey("code")},
        qualifier_columns={"is_remote": "is_cross_region"}, verbs={"visit_kind": lambda v: {"1": "outpatient"}.get(v, "other")},
        **kw)


def test_versions_plans_and_skipped_rules():
    t = make()
    assert (t.mapping_version, t.registry_version) == ("m1", "r1")
    assert [(p.entity, p.source_table_label, p.source_table_en, len(p.rules)) for p in t.list_plans()] == [
        ("encounter", "就诊", "visit", 6), ("charge", "费用", "charge", 4), ("organization", "机构", "clinic", 1)]
    assert t.skipped_rules == [("E7", "PROPOSED")]
    assert all(t.has_primary_key_source_for_plan(p) for p in t.list_plans())


def test_row_fields_confidence_lineage_and_link():
    t = make()
    out = t.transform_row(tenant_id="T-1", source_table="visit", row={
        "visit_no": "V9", "start": "2026/11/10 08:30:00", "sex": "2", "dx": "A01", "kind": "1", "days": "8.00"})
    (row,), (link,) = out.rows, out.links
    eid = surrogate_key("T-1", "V9")
    assert row.entity == "encounter" and row.canonical_id == eid
    assert row.fields == {"tenant_id": "T-1", "encounter_id": eid, "started_at": dt.datetime(2026, 11, 10, 8, 30),
                          "gender": "female", "dx": "A01.0", "kind": "outpatient", "days": 8,
                          "is_cross_region": True, "visit_class": "clinic"}
    assert row.field_confidence["dx"] == "high" and row.field_confidence["encounter_id"] == "high"
    assert [r.rule_id for r in row.field_lineage] == ["E1", "E2", "E3", "E4", "E5", "E6"]
    assert {r.source_system for r in row.field_lineage} == {"demo"}
    assert link.source_table == "visit" and link.source_pk == "V9"
    assert link.row_hash == surrogate_key("T-1", "encounter", "V9")


def test_missing_values_codes_codebooks_and_json_collect():
    t = make()
    (row,) = t.transform_row(tenant_id="T-1", source_table="费用", row={
        "rid": 1, "charge_no": "C1", "amt": "12.50", "fee_a": "3", "fee_b": " ", "type": "99"}).rows
    assert row.fields["amount"] == Decimal("12.50")
    assert row.fields["breakdown"] == {"fee_a": Decimal("3")}
    assert row.fields["type"] == "99" and row.field_confidence["type"] == "check"
    assert row.fields["line"] == surrogate_key("T-1", "C1", "12.50")
    assert row.canonical_id == surrogate_key("T-1", "C1"), "charge id from the key spec"
    assert [r.transform for r in row.field_lineage][-1] == "hash:PRIMARY_KEY_SPEC"
    (row,) = make().transform_row(tenant_id="T-1", source_table="就诊", row={"visit_no": None, "dx": "Z99"}).rows
    assert row.fields["encounter_id"] is None and row.field_confidence["encounter_id"] == "missing"
    assert row.fields["dx"] == "Z99" and row.field_confidence["dx"] == "check"


def test_direct_key_and_unknown_tables():
    t = make()
    (row,) = t.transform_row(tenant_id="T-1", source_table="clinic", row={"name": "X", "code": 42}).rows
    assert row.canonical_id == "42"
    assert t.transform_row(tenant_id="T-1", source_table="nope", row={}) == EntityRows()


@pytest.mark.parametrize("row,error", [
    ({"start": "2026-13-40"}, ValueError), ({"days": "8.5"}, ValueError), ({"dx": "A01", "kind": "1", "zz": 1}, None),
])
def test_bad_values_raise(row, error):
    if error is None:
        make().transform_row(tenant_id="T-1", source_table="就诊", row=row)
    else:
        with pytest.raises(error):
            make().transform_row(tenant_id="T-1", source_table="就诊", row=row)


def test_unknown_transform_tenant_and_schema_extension():
    bad = {**MAPPING, "mappings": [{"rule_id": "B", "source": {"table": "机构", "field": "n"},
                                    "target": {"entity": "organization", "field": "n"}, "transform": "rot13"}]}
    t = CanonicalTransformer(mapping=bad, registry=REGISTRY, canonical_schema=SCHEMA)
    with pytest.raises(ValueError, match="unknown transform type"):
        t.transform_row(tenant_id="T", source_table="机构", row={"n": "x"})
    with pytest.raises(ValueError, match="tenant_id"):
        make().transform_row(tenant_id="  ", source_table="就诊", row={})
    with pytest.raises(ValueError, match="redefine base entity"):
        make(schema_extension={"entities": [{"entity": "charge"}]})
    extended = make(schema_extension={"entities": [{"entity": "note", "primary_id": "note_id"}]})
    assert extended._pk_field_name("note") == "note_id"


def test_custom_tenant_validator_is_used_for_keys():
    t = make(validate_tenant=lambda value: str(value).strip().upper())
    (row,) = t.transform_row(tenant_id="t-1", source_table="就诊", row={"visit_no": "V9"}).rows
    assert row.canonical_id == surrogate_key("T-1", "V9") and row.fields["tenant_id"] == "t-1"
