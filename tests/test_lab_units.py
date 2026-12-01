"""Unit tests for the Decimal-exact UCUM clinical lab unit engine (lab_units.py)."""

from __future__ import annotations

from decimal import Decimal
import pytest

from unicare_align import (
    AnalyteConversionRule,
    CustomUnitRule,
    LAB_UNITS_RULES_VERSION,
    LabConversionTable,
    LabUnitConverter,
    convert_lab_unit,
)


def _sample_table() -> LabConversionTable:
    return LabConversionTable(
        table_id="lis-clinical-factors",
        table_version="2026.1",
        analyte_rules=(
            AnalyteConversionRule(
                analyte_code="2345-7",
                display_name="Glucose",
                molar_mass_g_per_mol=Decimal("180.156"),
                canonical_unit="mmol/L",
                source_authority="IUPAC-2021",
            ),
            AnalyteConversionRule(
                analyte_code="2160-0",
                display_name="Creatinine",
                molar_mass_g_per_mol=Decimal("113.12"),
                canonical_unit="umol/L",
                source_authority="IUPAC-2021",
            ),
        ),
        custom_rules=(
            # IFCC/NGSP HbA1c master equation: mmol/mol = 10.929 * % - 23.5
            CustomUnitRule(
                from_unit="%",
                to_unit="mmol/mol",
                scale=Decimal("10.929"),
                offset=Decimal("-23.5"),
                analyte_code="4548-4",
                source_authority="IFCC-NGSP-2010",
            ),
        ),
    )


def test_decimal_precision_no_binary_float_drift():
    # 0.1 + 0.2 style decimal exactness: 13.55 g/dL -> 135.5 g/L exactly
    receipt = convert_lab_unit("13.55", "g/dl", "g/L")
    assert receipt.value == Decimal("135.5")
    assert receipt.unit == "g/L"
    assert receipt.canonical_from_unit == "g/dL"
    assert receipt.method == "dimensional_linear"
    assert receipt.source_authority == "ucum-si-exact"
    assert receipt.rules_version == LAB_UNITS_RULES_VERSION
    assert len(receipt.receipt_digest) == 64

    # Repeating decimals respect explicit Decimal rounding mode
    r_up = convert_lab_unit("1.005", "g/dL", "g/dL", decimal_places=2, rounding_mode="ROUND_HALF_UP")
    r_even = convert_lab_unit("1.005", "g/dL", "g/dL", decimal_places=2, rounding_mode="ROUND_HALF_EVEN")
    assert r_up.value == Decimal("1.01")
    assert r_even.value == Decimal("1.00")
    assert r_up.to_dict()["value"] == "1.01"
    assert r_even.to_dict()["value"] == "1.00"


def test_external_table_stoichiometric_conversion_and_receipt():
    table = _sample_table()
    converter = LabUnitConverter(table=table)

    # Glucose: 90 mg/dL -> mmol/L using injected LOINC 2345-7 rule
    glu = converter.convert("90", "mg/dL", "mmol/L", analyte_code="2345-7", decimal_places=3)
    assert glu.value == Decimal("4.996")
    assert glu.method == "stoichiometric_molar_mass"
    assert glu.source_authority == "IUPAC-2021"
    assert glu.used_molar_mass == Decimal("180.156")
    assert glu.table_id == "lis-clinical-factors"
    assert glu.table_version == "2026.1"
    assert glu.table_digest == table.table_digest

    # Creatinine: 1.0 mg/dL -> umol/L (with Unicode micro sign)
    cr = converter.convert(Decimal("1.0"), "mg/dL", "μmol/L", analyte_code="2160-0", decimal_places=1)
    assert cr.value == Decimal("88.4")
    assert cr.unit == "umol/L"

    # Receipt digest is deterministic across identical calls
    cr2 = converter.convert("1.0", "mg/dL", "μmol/L", analyte_code="2160-0", decimal_places=1)
    assert cr.receipt_digest == cr2.receipt_digest


def test_external_custom_affine_rule_forward_and_inverse():
    table = _sample_table()
    converter = LabUnitConverter(table=table)

    # Forward: 6.5% -> 47.5385 -> 47.5 mmol/mol
    fwd = converter.convert("6.5", "%", "mmol/mol", analyte_code="4548-4", decimal_places=1)
    assert fwd.value == Decimal("47.5")
    assert fwd.method == "custom_rule_forward"
    assert fwd.source_authority == "IFCC-NGSP-2010"

    # Inverse: 47.5385 mmol/mol -> 6.5%
    inv = converter.convert("47.5385", "mmol/mol", "%", analyte_code="4548-4", decimal_places=2)
    assert inv.value == Decimal("6.50")
    assert inv.method == "custom_rule_inverse"

    # Analyte-scoped custom rule does not apply to another analyte
    with pytest.raises(ValueError, match="unsupported UCUM"):
        converter.convert("6.5", "%", "mmol/mol", analyte_code="9999-9")


def test_table_serialization_roundtrip_and_digest_stability():
    table = _sample_table()
    reloaded = LabConversionTable.from_dict(table.to_dict())
    assert reloaded == table
    assert reloaded.table_digest == table.table_digest


def test_temperature_and_validation_errors():
    c = convert_lab_unit("98.6", "°F", "Cel", decimal_places=1)
    assert c.value == Decimal("37.0")
    assert c.method == "temperature_affine"

    with pytest.raises(ValueError, match="molar_mass_g_per_mol"):
        convert_lab_unit("90", "mg/dL", "mmol/L")
    with pytest.raises(ValueError, match="incompatible"):
        convert_lab_unit("10", "kg", "mL")
    with pytest.raises(ValueError, match="not bool"):
        convert_lab_unit(True, "kg", "g")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="finite"):
        convert_lab_unit("NaN", "kg", "g")


def test_batch_record_conversion_with_table_canonical_units():
    table = _sample_table()
    converter = LabUnitConverter(table=table)
    rows = [
        {"record_id": "L1", "analyte_code": "2345-7", "value": "90", "unit": "mg/dl"},
        {"record_id": "L2", "analyte_code": "2160-0", "value": "1.0", "unit": "mg/dL"},
        {"record_id": "L3", "analyte_code": "UNKNOWN", "value": "5.0", "unit": "mmol/L"},
        {"record_id": "L4", "analyte_code": "2345-7", "value": "bad-num", "unit": "mg/dL"},
    ]
    batch = converter.convert_batch(rows, decimal_places=2)
    assert batch.converted_count == 2
    assert batch.skipped_count == 1
    assert len(batch.errors) == 1
    assert batch.errors[0]["index"] == 3
    assert batch.table_digest == table.table_digest
    assert len(batch.batch_digest) == 64

    assert batch.records[0]["value"] == "5.00"
    assert batch.records[0]["unit"] == "mmol/L"
    assert batch.records[0]["unit_conversion_receipt"]["table_digest"] == table.table_digest
    assert batch.records[1]["value"] == "88.40"
    assert batch.records[1]["unit"] == "umol/L"
    assert batch.records[2]["value"] == "5.0"  # skipped cleanly
