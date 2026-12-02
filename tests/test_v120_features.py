"""Tests for subgroup fairness audit, CDA XML parsing, and DICOM metadata header handling."""

from __future__ import annotations

import json
import struct
import pytest

from unicare_align import (
    CDA_RULES_VERSION,
    DICOM_META_RULES_VERSION,
    FAIRNESS_RULES_VERSION,
    audit_subgroup_fairness,
    build_dicom_part10_bytes,
    cda_to_fhir_composition,
    deidentify_dicom_header,
    parse_cda_xml,
    parse_dicom_header,
)
from unicare_align.cli import main as cli_main


# ---------------------------------------------------------------------------
# 1. Subgroup fairness & representation audit
# ---------------------------------------------------------------------------


def test_subgroup_fairness_detects_missingness_disparity_and_underrepresentation():
    rows = (
        [{"site": "A", "sex": "F", "lab_glu": 5.4, "label": 1} for _ in range(10)]
        + [{"site": "A", "sex": "M", "lab_glu": 5.8, "label": 0} for _ in range(10)]
        # Site B has 80% missing lab_glu and small count -> ALERT
        + [{"site": "B", "sex": "F", "lab_glu": None, "label": 1} for _ in range(4)]
        + [{"site": "B", "sex": "F", "lab_glu": 6.1, "label": 1}]
    )
    report = audit_subgroup_fairness(
        rows,
        group_columns=("site", "sex"),
        feature_columns=("lab_glu",),
        label_column="label",
        positive_label=1,
    )
    assert report.rules_version == FAIRNESS_RULES_VERSION
    assert report.record_count == 25
    assert report.status == "ALERT"
    site_audit = next(a for a in report.audits if a.attribute == "site")
    assert site_audit.max_missingness_gap == pytest.approx(0.8)
    assert site_audit.status == "ALERT"


# ---------------------------------------------------------------------------
# 2. CDA XML parsing & FHIR Composition mapping
# ---------------------------------------------------------------------------

SAMPLE_CDA = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <templateId root="2.16.156.10011.2.1.1.57"/>
  <id extension="DOC-2026-001"/>
  <code code="C0053" codeSystem="2.16.156.10011.2.4" displayName="出院小结"/>
  <title>出院小结</title>
  <effectiveTime value="20261108"/>
  <recordTarget>
    <patientRole>
      <id extension="P9001"/>
      <patient>
        <name>李四</name>
        <administrativeGenderCode code="2" displayName="女"/>
        <birthTime value="19880512"/>
      </patient>
    </patientRole>
  </recordTarget>
  <custodian>
    <assignedCustodian>
      <representedCustodianOrganization>
        <name>示例医院</name>
      </representedCustodianOrganization>
    </assignedCustodian>
  </custodian>
  <component>
    <structuredBody>
      <component>
        <section>
          <code code="10154-3" codeSystem="2.16.840.1.113883.6.1" displayName="Chief Complaint"/>
          <title>主诉</title>
          <text><paragraph>反复咳嗽1周。</paragraph></text>
        </section>
      </component>
      <component>
        <section>
          <code code="11535-2" codeSystem="2.16.840.1.113883.6.1" displayName="Hospital Discharge Diagnosis"/>
          <title>出院诊断</title>
          <text>社区获得性肺炎。</text>
        </section>
      </component>
    </structuredBody>
  </component>
</ClinicalDocument>
"""


def test_parse_cda_xml_and_fhir_composition():
    doc = parse_cda_xml(SAMPLE_CDA)
    assert doc.rules_version == CDA_RULES_VERSION
    assert doc.document_id == "DOC-2026-001"
    assert doc.title == "出院小结"
    assert doc.effective_time == "2026-11-08"
    assert doc.patient == {"id": "P9001", "name": "李四", "gender": "female", "birth_date": "1988-05-12"}
    assert doc.custodian == "示例医院"
    assert len(doc.sections) == 2
    assert doc.sections[0].text == "反复咳嗽1周。"

    fhir = cda_to_fhir_composition(doc)
    assert [r["resourceType"] for r in fhir] == ["Patient", "Composition"]
    assert fhir[0]["id"] == "P9001"
    assert fhir[1]["subject"] == {"reference": "Patient/P9001"}
    assert len(fhir[1]["section"]) == 2


def test_parse_cda_rejects_doctype_xxe():
    evil = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><ClinicalDocument/>'
    with pytest.raises(ValueError, match="DTD"):
        parse_cda_xml(evil)


# ---------------------------------------------------------------------------
# 3. DICOM Part 10 metadata header parsing & deterministic de-identification
# ---------------------------------------------------------------------------


def test_dicom_header_parse_stops_before_pixel_data_and_deidentifies():
    header_bytes = build_dicom_part10_bytes({
        (0x0002, 0x0010): ("UI", "1.2.840.10008.1.2.1"),
        (0x0008, 0x0018): ("UI", "1.2.826.0.1.3680043.8.498.1"),
        (0x0008, 0x0020): ("DA", "20261108"),
        (0x0008, 0x0060): ("CS", "CT"),
        (0x0008, 0x0080): ("LO", "Example Hospital"),
        (0x0010, 0x0010): ("PN", "ZHANG^SAN"),
        (0x0010, 0x0020): ("LO", "PAT-8888"),
        (0x0010, 0x0030): ("DA", "19850615"),
        (0x0010, 0x0040): ("CS", "M"),
        (0x0020, 0x000D): ("UI", "1.2.826.0.1.3680043.8.498.2"),
        (0x0020, 0x000E): ("UI", "1.2.826.0.1.3680043.8.498.3"),
    })
    # Append Pixel Data tag (7FE0,0010) + dummy pixels to verify early stop
    pixel_tail = struct.pack("<HH2sHI", 0x7FE0, 0x0010, b"OW", 0, 16) + b"\x00" * 16
    parsed = parse_dicom_header(header_bytes + pixel_tail)
    assert parsed.rules_version == DICOM_META_RULES_VERSION
    assert parsed.tags["Modality"] == "CT"
    assert parsed.tags["PatientName"] == "ZHANG^SAN"
    assert parsed.tags["PatientID"] == "PAT-8888"
    assert "7FE0,0010" not in parsed.tags

    deid1 = deidentify_dicom_header(parsed, secret="dicom-secret-key-2026", tenant_id="hosp-a")
    deid2 = deidentify_dicom_header(parsed, secret="dicom-secret-key-2026", tenant_id="hosp-a")
    assert deid1.output_digest == deid2.output_digest
    assert "PatientName" not in deid1.tags
    assert "InstitutionName" not in deid1.tags
    assert deid1.tags["Modality"] == "CT"
    assert deid1.tags["PatientSex"] == "M"
    assert deid1.tags["PatientID"] != "PAT-8888"
    assert deid1.tags["StudyInstanceUID"].startswith("2.25.")
    assert deid1.tags["StudyDate"] != "20261108"


# ---------------------------------------------------------------------------
# 4. CLI smoke tests for fairness-audit, cda-to-fhir, dicom-inspect
# ---------------------------------------------------------------------------


def test_cli_fairness_cda_and_dicom(tmp_path, capsys):
    # fairness-audit
    f_in = tmp_path / "cohort.json"
    f_in.write_text(json.dumps([{"sex": "M", "x": 1}, {"sex": "F", "x": None}]), encoding="utf-8")
    assert cli_main(["fairness-audit", str(f_in), "--group", "sex", "--feature", "x", "--fail-on-alert"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "ALERT"

    # cda-to-fhir
    cda_in = tmp_path / "doc.xml"
    cda_in.write_text(SAMPLE_CDA, encoding="utf-8")
    assert cli_main(["cda-to-fhir", str(cda_in)]) == 0
    assert json.loads(capsys.readouterr().out)[1]["resourceType"] == "Composition"

    # dicom-inspect --deid
    dcm_in = tmp_path / "img.dcm"
    dcm_in.write_bytes(build_dicom_part10_bytes({
        (0x0008, 0x0060): ("CS", "MR"),
        (0x0010, 0x0010): ("PN", "DOE^JANE"),
        (0x0010, 0x0020): ("LO", "P-1"),
    }))
    assert cli_main(["dicom-inspect", str(dcm_in), "--deid", "--secret", "dicom-secret-key-2026", "--tenant-id", "t1"]) == 0
    dcm_out = json.loads(capsys.readouterr().out)
    assert "PatientName" not in dcm_out["tags"]
    assert dcm_out["tags"]["Modality"] == "MR"
