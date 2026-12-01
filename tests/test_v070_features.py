"""Tests for v0.7.0 capabilities: UCUM unit conversion, HL7 OBR/ORC/RXE mapping, and CLI ucum."""

from __future__ import annotations

import json
import math
import pytest

from unicare_align import (
    UCUM_RULES_VERSION,
    are_ucum_compatible,
    canonicalize_ucum,
    convert_ucum,
    hl7v2_to_fhir,
    parse_hl7v2,
    standardize_ucum_record,
    ucum_dimension,
)
from unicare_align.cli import main as cli_main


# ---------------------------------------------------------------------------
# 1. UCUM unit conversion
# ---------------------------------------------------------------------------


def test_ucum_canonicalize_and_dimension():
    assert canonicalize_ucum("  μmol/l ") == "umol/L"
    assert canonicalize_ucum("µg/dl") == "ug/dL"
    assert canonicalize_ucum("mmHg") == "mm[Hg]"
    assert canonicalize_ucum("°C") == "Cel"
    assert canonicalize_ucum("°F") == "[degF]"
    assert canonicalize_ucum("g/dl") == "g/dL"
    assert ucum_dimension("mg/dL") == "mass_concentration"
    assert ucum_dimension("mmol/L") == "molar_concentration"
    assert ucum_dimension("mmHg") == "pressure"
    assert ucum_dimension("unknown_unit_xyz") is None


def test_ucum_pure_dimensional_conversions():
    hb = convert_ucum(13.5, "g/dL", "g/L", round_digits=4)
    assert hb.value == 135.0
    assert hb.unit == "g/L"
    assert hb.dimension == "mass_concentration"
    assert hb.rules_version == UCUM_RULES_VERSION

    bp = convert_ucum(120.0, "mmHg", "kPa", round_digits=2)
    assert bp.value == 16.0
    assert bp.unit == "kPa"

    enz = convert_ucum(1.0, "ukat/L", "U/L", round_digits=4)
    assert enz.value == 60.0

    temp = convert_ucum(98.6, "°F", "Cel", round_digits=1)
    assert temp.value == 37.0
    assert temp.factor is None

    kelvin = convert_ucum(0.0, "Cel", "K", round_digits=2)
    assert kelvin.value == 273.15


def test_ucum_stoichiometric_mass_molar_conversion():
    # Glucose (180.156 g/mol): 90 mg/dL -> ~4.996 mmol/L
    assert not are_ucum_compatible("mg/dL", "mmol/L")
    assert are_ucum_compatible("mg/dL", "mmol/L", molar_mass_g_per_mol=180.156)

    glu = convert_ucum(90.0, "mg/dL", "mmol/L", molar_mass_g_per_mol=180.156, round_digits=3)
    assert glu.value == 4.996
    assert glu.used_molar_mass == 180.156
    assert glu.dimension == "mass_concentration->molar_concentration"

    back = convert_ucum(glu.value, "mmol/L", "mg/dL", molar_mass_g_per_mol=180.156, round_digits=1)
    assert back.value == 90.0

    # Creatinine (113.12 g/mol): 1.0 mg/dL -> ~88.4 umol/L
    cr = convert_ucum(1.0, "mg/dL", "μmol/L", molar_mass_g_per_mol=113.12, round_digits=1)
    assert cr.value == 88.4
    assert cr.unit == "umol/L"


def test_ucum_validation_errors():
    with pytest.raises(ValueError, match="molar_mass_g_per_mol"):
        convert_ucum(90.0, "mg/dL", "mmol/L")
    with pytest.raises(ValueError, match="incompatible"):
        convert_ucum(10.0, "kg", "mL")
    with pytest.raises(ValueError, match="finite"):
        convert_ucum(math.nan, "kg", "g")
    with pytest.raises(ValueError, match="finite"):
        convert_ucum(True, "kg", "g")  # type: ignore[arg-type]


def test_standardize_ucum_record_preserves_provenance():
    rec = {"lab_code": "GLU", "value": 90.0, "unit": "mg/dl"}
    out = standardize_ucum_record(
        rec,
        target_unit="mmol/L",
        molar_mass_g_per_mol=180.156,
        round_digits=3,
    )
    assert rec["value"] == 90.0  # input untouched
    assert out["value"] == 4.996
    assert out["unit"] == "mmol/L"
    assert out["ucum_conversion"]["original_unit"] == "mg/dl"
    assert out["ucum_conversion"]["canonical_from_unit"] == "mg/dL"


# ---------------------------------------------------------------------------
# 2. HL7 v2 OBR / ORC / RXE -> FHIR R4 (fhir-r4-v2)
# ---------------------------------------------------------------------------

HL7_CLINICAL_ORDER = "\r".join([
    "MSH|^~\\&|HIS|HOSP|LAB|HOSP|20261108100000+0800||ORU^R01|MSG007|P|2.5",
    "PID|1||P10001^^^HOSP^MR||ZHANG^SAN||19850615|M",
    "PV1|1|O|||||||||||||||||V20261108",
    "OBR|1|PLACER-01|FILLER-01|24323-8^Comprehensive metabolic panel^LN|||20261108093000+0800|||||||||||||||20261108101500+0800|||F",
    "OBX|1|NM|2345-7^Glucose^LN||7.8|mmol/L^mmol/L^UCUM|3.9-6.1|H|||F|||20261108093000+0800",
    "ORC|NW|ORD-5001|FIL-5001||IP||||20261108102000+0800",
    "RXE|1^BID|860975^Metformin 500 MG Oral Tablet^RXNORM|500||mg^mg^UCUM||Take with meals",
])


def test_hl7_obr_orc_rxe_mapped_in_fhir_r4_v2():
    parsed = parse_hl7v2(HL7_CLINICAL_ORDER)
    resources = hl7v2_to_fhir(parsed, profile="fhir-r4-v2")
    by_type = {}
    for res in resources:
        by_type.setdefault(res["resourceType"], []).append(res)

    assert len(by_type["DiagnosticReport"]) == 1
    dr = by_type["DiagnosticReport"][0]
    assert dr["id"] == "FILLER-01"
    assert dr["status"] == "final"
    assert dr["code"]["coding"][0]["code"] == "24323-8"
    assert dr["code"]["coding"][0]["system"] == "http://loinc.org"
    assert dr["effectiveDateTime"] == "2026-11-08T09:30:00+08:00"
    assert dr["issued"] == "2026-11-08T10:15:00+08:00"
    assert dr["result"] == [{"reference": "Observation/observation-1"}]
    assert dr["encounter"] == {"reference": "Encounter/V20261108"}

    assert len(by_type["MedicationRequest"]) == 1
    mr = by_type["MedicationRequest"][0]
    assert mr["id"] == "FIL-5001"
    assert mr["status"] == "active"
    assert mr["intent"] == "order"
    assert mr["medicationCodeableConcept"]["coding"][0]["code"] == "860975"
    assert mr["authoredOn"] == "2026-11-08T10:20:00+08:00"
    assert mr["dosageInstruction"][0]["text"] == "Take with meals"
    assert mr["dosageInstruction"][0]["doseAndRate"][0]["doseQuantity"] == {
        "value": 500,
        "unit": "mg",
        "system": "http://unitsofmeasure.org",
        "code": "mg",
    }


def test_hl7_legacy_profile_unaffected_by_obr_orc_rxe():
    parsed = parse_hl7v2(HL7_CLINICAL_ORDER)
    legacy = hl7v2_to_fhir(parsed, profile="unicareos-standardization-v1")
    types = {r["resourceType"] for r in legacy}
    assert types == {"Patient", "Encounter", "Observation"}


# ---------------------------------------------------------------------------
# 3. CLI ucum command
# ---------------------------------------------------------------------------


def test_cli_ucum_command(capsys):
    rc = cli_main(["ucum", "90", "mg/dL", "mmol/L", "--molar-mass", "180.156", "--round", "3"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["value"] == 4.996
    assert payload["unit"] == "mmol/L"
    assert payload["canonical_from_unit"] == "mg/dL"
