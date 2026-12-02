"""Tests for v1.4.0: OMOP CDM v5.4 mapping, optional Arrow bridge, and benchmark harness."""

from __future__ import annotations

import json
import pytest

from unicare_align import (
    OMOP_CDM_VERSION,
    OMOP_RULES_VERSION,
    ColumnQualitySpec,
    DatasetQualitySpec,
    build_baseline_profile,
    build_fhir_bundle,
    detect_drift_arrow,
    fhir_to_omop,
    hl7v2_to_fhir,
    iter_arrow_batches_as_dicts,
    omop_surrogate_id,
    parse_hl7v2_ordered,
    profile_arrow,
)
from unicare_align.cli import main as cli_main


HL7_FULL = "\r".join([
    "MSH|^~\\&|HIS|HOSP|LAB|HOSP|20261108100000+0800||ORU^R01|MSG140|P|2.5",
    "PID|1||P30001^^^HOSP^MR||ZHAO^LIU||19790320|M",
    "PV1|1|I|||||||||||||||||V30001|||||||||||||||||||||||||202611080800+0800",
    "OBR|1|PL1|FL1|24323-8^CMP^LN|||20261108090000+0800|||||||||||||||20261108093000+0800|||F",
    "OBX|1|NM|2345-7^Glucose^LN||6.8|mmol/L^mmol/L^UCUM|3.9-6.1|H|||F|||20261108090000+0800",
    "DG1|1|I10|E11.9^Type 2 diabetes^I10||20261108093000+0800",
    "ORC|NW|ORD1|FIL1||IP||||20261108100000+0800",
    "RXE|1^BID|860975^Metformin 500 MG^RXNORM|500||mg^mg^UCUM||With meals",
    "PR1|1|ICD9|47.01^Appendectomy^I9|Appendectomy|20261108083000+0800",
])


def test_fhir_bundle_to_omop_cdm_v54():
    resources = hl7v2_to_fhir(parse_hl7v2_ordered(HL7_FULL))
    bundle = build_fhir_bundle(resources, bundle_type="collection")
    concept_map = {
        "http://hl7.org/fhir/sid/icd-10|E11.9": 201826,
        "http://loinc.org|2345-7": 3004501,
    }
    omop = fhir_to_omop(bundle, concept_map=concept_map)
    assert omop.cdm_version == OMOP_CDM_VERSION == "5.4"
    assert omop.rules_version == OMOP_RULES_VERSION
    assert len(omop.person) == 1
    assert omop.person[0]["person_id"] == omop_surrogate_id("person", "P30001")
    assert omop.person[0]["gender_concept_id"] == 8507
    assert omop.person[0]["year_of_birth"] == 1979
    assert len(omop.visit_occurrence) == 1
    assert omop.visit_occurrence[0]["visit_concept_id"] == 9201
    assert omop.condition_occurrence[0]["condition_concept_id"] == 201826
    assert omop.measurement[0]["measurement_concept_id"] == 3004501
    assert omop.measurement[0]["value_as_number"] == 6.8
    assert omop.drug_exposure[0]["drug_concept_id"] == 0
    assert omop.drug_exposure[0]["quantity"] == 500
    assert omop.procedure_occurrence[0]["procedure_source_value"] == "47.01"
    assert omop.unmapped_source_codes["drug"] == 1
    assert omop.unmapped_source_codes["procedure"] == 1


class _FakeRecordBatch:
    def __init__(self, rows):
        self._rows = rows

    def to_pylist(self):
        return list(self._rows)


class _FakeArrowTable:
    def __init__(self, rows):
        self._rows = rows

    def to_batches(self, max_chunksize=10_000):
        for i in range(0, len(self._rows), max_chunksize):
            yield _FakeRecordBatch(self._rows[i:i + max_chunksize])


def test_arrow_bridge_streaming_profile_and_drift():
    rows = [{"patient_id": f"P{i}", "glucose": 5.0 + (i % 5) * 0.2} for i in range(12)]
    fake_table = _FakeArrowTable(rows)
    chunks = list(iter_arrow_batches_as_dicts(fake_table, batch_size=5))
    assert [len(c) for c in chunks] == [5, 5, 2]

    spec = DatasetQualitySpec(columns=(ColumnQualitySpec("patient_id", required=True, unique=True),))
    prof = profile_arrow(fake_table, spec, batch_size=5)
    assert prof.row_count == 12
    assert prof.dimensions["completeness"] == 1.0
    assert prof.dimensions["uniqueness"] == 1.0

    baseline = build_baseline_profile(rows, numeric_columns=("glucose",))
    drift = detect_drift_arrow(fake_table, baseline, batch_size=5)
    assert drift.status == "OK"
    assert drift.observed_row_count == 12


def test_cli_fhir_to_omop(tmp_path, capsys):
    resources = hl7v2_to_fhir(parse_hl7v2_ordered(HL7_FULL))
    p = tmp_path / "fhir.json"
    p.write_text(json.dumps(resources), encoding="utf-8")
    assert cli_main(["fhir-to-omop", str(p)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["cdm_version"] == "5.4"
    assert out["table_counts"]["person"] == 1
    assert out["table_counts"]["measurement"] == 1
