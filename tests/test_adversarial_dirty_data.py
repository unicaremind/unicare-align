"""Adversarial Chinese/international dirty healthcare data regression tests."""

from __future__ import annotations

from decimal import Decimal
import pytest

from unicare_align import (
    LabUnitConverter,
    canonicalize_ucum,
    chunk_clinical_text,
    deidentify_text,
    fhir_to_omop,
    hl7v2_to_fhir,
    parse_cda_xml,
    parse_csv_records,
    parse_dicom_header,
    parse_hl7v2_ordered,
    standardize_record,
)


def test_dirty_hl7_truncated_segments_and_unicode_escapes():
    dirty_hl7 = "\r\n".join([
        "MSH|^~\\&|HIS|一院|ALIGN|一院|20261108||ORU^R01|M1|P|2.5",
        "PID|1||住院号 001||张^三||19850230|男",  # invalid date 1985-02-30, space+CJK id
        "OBR|1||",
        "OBX|1|NM|2345-7^血糖^LN||not-a-number|mmol/L",  # NM with non-numeric text
        "OBX|2|ST|||",  # empty OBX
        "AL1|1|DA||INVALID_SEV|",  # empty allergen + unknown severity
        "PR1|1|||",  # empty procedure
    ])
    resources = hl7v2_to_fhir(parse_hl7v2_ordered(dirty_hl7))
    patient = next(r for r in resources if r["resourceType"] == "Patient")
    assert patient["id"].startswith("patient-")
    assert "birthDate" not in patient  # invalid Feb 30 omitted, never invented
    assert patient["gender"] == "male"
    # Should map cleanly to OMOP without crashing
    omop = fhir_to_omop(resources)
    assert len(omop.person) == 1


def test_dirty_ucum_unicode_micro_and_case_variants():
    for raw, expected in [
        ("  μmol/l  ", "umol/L"),
        ("µg/DL", "ug/dL"),
        ("MG/DL", "mg/dL"),
        ("mmHg", "mm[Hg]"),
        ("°C", "Cel"),
    ]:
        assert canonicalize_ucum(raw) == expected

    # Decimal engine rejects non-numeric/NaN/Inf cleanly
    conv = LabUnitConverter()
    for bad in ("", "N/A", "NaN", "Infinity", None, True):
        with pytest.raises(ValueError):
            conv.convert(bad, "mg/dL", "g/L")  # type: ignore[arg-type]


def test_dirty_text_deid_and_chunking_edge_cases():
    # Empty / whitespace-only notes
    deid_empty = deidentify_text("")
    assert deid_empty.redacted_text == ""
    assert deid_empty.spans == ()

    chunk_empty = chunk_clinical_text("   \n  ", source_record_id="EMPTY-1")
    assert chunk_empty.chunks == ()

    # Full-width punctuation & adjacent PHI
    messy = "患者姓名：王小明；手机：139-1234-5678；住院号：ZY_2026-99；邮箱：doc@hosp.cn。"
    res = deidentify_text(messy)
    assert "王小明" not in res.redacted_text
    assert "139-1234-5678" not in res.redacted_text
    assert "ZY_2026-99" not in res.redacted_text
    assert "doc@hosp.cn" not in res.redacted_text


def test_dirty_cda_and_dicom_fail_closed():
    with pytest.raises(ValueError):
        parse_cda_xml("<NotClinicalDocument/>")
    with pytest.raises(ValueError):
        parse_cda_xml("not xml at all")
    with pytest.raises(ValueError):
        parse_dicom_header(b"too short")
    with pytest.raises(ValueError):
        parse_dicom_header(b"\x00" * 132)  # missing DICM magic


def test_dirty_csv_bom_and_ragged_rows():
    rows = parse_csv_records("\ufeffid,val\r\n1,a,extra\r\n2\r\n")
    assert len(rows) == 2
    assert rows[0][None] == ["extra"]
    # Standardize preserves unparseable dates without silent corruption
    out = standardize_record({"date": "2026-02-31", "gender": "未知代码"})
    assert out["date"] == "2026-02-31"
    assert out["gender"] == "未知代码"
