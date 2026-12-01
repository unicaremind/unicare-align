"""Tests for v1.1.0 capabilities: FHIR Bundle/NDJSON, multi-OBR/AL1/PR1, and scale guardrails."""

from __future__ import annotations

import json
import pytest

from unicare_align import (
    ColumnQualitySpec,
    DatasetQualitySpec,
    LinkageConfig,
    LinkageFieldRule,
    QualityAccumulator,
    build_fhir_bundle,
    hl7v2_to_fhir,
    iter_fhir_ndjson,
    link_records,
    parse_hl7v2_ordered,
    validate_fhir_bundle_references,
    validate_wire_payload,
    write_fhir_ndjson,
)
from unicare_align.cli import main as cli_main


# ---------------------------------------------------------------------------
# 1. Multi-OBR positional attribution + AL1 / PR1 + FHIR Bundle & NDJSON
# ---------------------------------------------------------------------------

MULTI_OBR_HL7 = "\r".join([
    "MSH|^~\\&|HIS|HOSP|LAB|HOSP|20261108100000+0800||ORU^R01|MSG110|P|2.5",
    "PID|1||P20001^^^HOSP^MR||LI^SI||19820410|F",
    "PV1|1|I|||||||||||||||||V20001",
    "AL1|1|DA|PCN^Penicillin^SCT|SV|Anaphylaxis~Hives",
    "PR1|1|ICD9|47.01^Laparoscopic appendectomy^I9|Laparoscopic appendectomy|20261108080000+0800",
    "OBR|1|P-CBC|F-CBC|58410-2^CBC panel^LN|||20261108090000+0800|||||||||||||||20261108093000+0800|||F",
    "OBX|1|NM|718-7^Hemoglobin^LN||13.5|g/dL^g/dL^UCUM|12.0-16.0|N|||F",
    "NTE|1|L|CBC note on hemoglobin",
    "OBR|2|P-BMP|F-BMP|24323-8^BMP panel^LN|||20261108091000+0800|||||||||||||||20261108094000+0800|||F",
    "OBX|1|NM|2345-7^Glucose^LN||6.4|mmol/L^mmol/L^UCUM|3.9-6.1|H|||F",
    "NTE|1|L|BMP note on glucose",
])


def test_multi_obr_positional_attribution_and_al1_pr1():
    parsed = parse_hl7v2_ordered(MULTI_OBR_HL7)
    resources = hl7v2_to_fhir(parsed, profile="fhir-r4-v2")
    by_type = {}
    for res in resources:
        by_type.setdefault(res["resourceType"], []).append(res)

    # Multi-OBR: each DiagnosticReport gets only its own Observation
    reports = {dr["id"]: dr for dr in by_type["DiagnosticReport"]}
    assert reports["F-CBC"]["result"] == [{"reference": "Observation/observation-1"}]
    assert reports["F-BMP"]["result"] == [{"reference": "Observation/observation-2"}]

    # Positional NTE: each Observation gets its own note
    obs = {o["id"]: o for o in by_type["Observation"]}
    assert obs["observation-1"]["note"] == [{"text": "CBC note on hemoglobin"}]
    assert obs["observation-2"]["note"] == [{"text": "BMP note on glucose"}]

    # AL1 -> AllergyIntolerance
    assert len(by_type["AllergyIntolerance"]) == 1
    al = by_type["AllergyIntolerance"][0]
    assert al["criticality"] == "high"
    assert al["patient"] == {"reference": "Patient/P20001"}
    assert al["code"]["coding"][0]["code"] == "PCN"
    assert len(al["reaction"]) == 2

    # PR1 -> Procedure
    assert len(by_type["Procedure"]) == 1
    pr = by_type["Procedure"][0]
    assert pr["status"] == "completed"
    assert pr["performedDateTime"] == "2026-11-08T08:00:00+08:00"
    assert pr["subject"] == {"reference": "Patient/P20001"}


def test_fhir_bundle_reference_integrity_and_ndjson():
    resources = hl7v2_to_fhir(parse_hl7v2_ordered(MULTI_OBR_HL7))
    bundle = build_fhir_bundle(resources, bundle_type="transaction")
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "transaction"
    assert len(bundle["entry"]) == len(resources)
    assert bundle["entry"][0]["request"]["method"] == "PUT"

    report = validate_fhir_bundle_references(bundle)
    assert report.valid is True
    assert report.dangling_references == ()
    assert report.duplicate_ids == ()

    # Dangling reference detected
    broken = [
        {"resourceType": "Observation", "id": "obs-1", "subject": {"reference": "Patient/MISSING"}},
    ]
    bad_report = validate_fhir_bundle_references(broken)
    assert bad_report.valid is False
    assert bad_report.dangling_references[0]["reference"] == "Patient/MISSING"

    # NDJSON roundtrip
    ndjson_text = write_fhir_ndjson(resources)
    restored = list(iter_fhir_ndjson(ndjson_text))
    assert restored == resources


def test_cli_hl7_to_fhir_bundle_and_ndjson(tmp_path, capsys):
    hl7_path = tmp_path / "msg.hl7"
    hl7_path.write_text(MULTI_OBR_HL7, encoding="utf-8")

    assert cli_main(["hl7-to-fhir", str(hl7_path), "--bundle", "collection"]) == 0
    b_out = json.loads(capsys.readouterr().out)
    assert b_out["resourceType"] == "Bundle"
    assert b_out["type"] == "collection"

    assert cli_main(["hl7-to-fhir", str(hl7_path), "--ndjson"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == len(b_out["entry"])


# ---------------------------------------------------------------------------
# 2. Scale & Memory Guardrails (linkage + QualityAccumulator)
# ---------------------------------------------------------------------------


def test_linkage_multi_pass_blocking_and_max_block_size():
    records = [
        # Typo in birth_date on R2, but same phone -> caught by 2nd blocking scheme!
        {"record_id": "R1", "patient_name": "Chen Wei", "birth_date": "1990-05-01", "phone": "13800138000"},
        {"record_id": "R2", "patient_name": "Chen Wei", "birth_date": "1990-05-02", "phone": "13800138000"},
    ]
    cfg = LinkageConfig(
        blocking_schemes=(("birth_date",), ("phone",)),
        rules=(
            LinkageFieldRule("patient_name", "exact", weight=2.0),
            LinkageFieldRule("phone", "digits_only", weight=2.0),
            LinkageFieldRule("birth_date", "date_iso", weight=0.5),
        ),
        auto_merge_threshold=0.8,
        review_threshold=0.6,
    )
    rep = link_records(records, cfg)
    assert len(rep.matches) == 1
    assert rep.candidate_pairs_evaluated == 1  # deduplicated across schemes

    # Hot block guardrail skips oversized block cleanly
    hot_records = [
        {"record_id": f"H{i}", "patient_name": "Anon", "birth_date": None}
        for i in range(6)
    ]
    cfg_cap = LinkageConfig(
        blocking_fields=("birth_date",),
        max_block_size=3,
        rules=(LinkageFieldRule("patient_name", "exact"),),
    )
    rep_cap = link_records(hot_records, cfg_cap)
    assert rep_cap.candidate_pairs_evaluated == 0
    assert len(rep_cap.skipped_blocks) == 1
    assert rep_cap.skipped_blocks[0]["size"] == 6
    validate_wire_payload("linkage-report", rep_cap.to_dict())


def test_quality_accumulator_max_unique_tracked_guardrail():
    spec = DatasetQualitySpec(columns=(ColumnQualitySpec("patient_id", unique=True),))
    acc1 = QualityAccumulator(spec, max_unique_tracked=3).update(
        [{"patient_id": f"P{i}"} for i in range(5)]
    )
    acc2 = QualityAccumulator(spec, max_unique_tracked=3).update(
        [{"patient_id": f"P{i}"} for i in range(5, 8)]
    )
    acc1.merge(acc2)
    res = acc1.finalize()
    uniq = next(d for d in res.breakdown if d.dimension == "uniqueness")
    assert uniq.details["capped_columns"] == ["patient_id"]
    assert uniq.details["max_unique_tracked"] == 3
    assert uniq.passed == 3
    assert uniq.evaluated == 8
