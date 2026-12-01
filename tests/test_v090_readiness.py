"""Tests for v0.9.0 v1.0.0-readiness: deprecation audit, wire contract validators, and CLI gates."""

from __future__ import annotations

from decimal import Decimal
import json
import warnings
import pytest

from unicare_align import (
    AnalyteConversionRule,
    LabConversionTable,
    LabUnitConverter,
    V1_DEFAULT_PROFILES,
    audit_v1_readiness,
    build_baseline_profile,
    build_dataset_manifest,
    check_profile_deprecation,
    default_patient_linkage_config,
    detect_drift,
    link_records,
    validate_wire_payload,
    warn_if_compat_profile,
)
from unicare_align.cli import main as cli_main


def test_v1_readiness_audit_and_deprecation_warning():
    notice = check_profile_deprecation("unicareos-standardization-v1")
    assert notice is not None
    assert notice.replacement == "fhir-r4-v2"
    assert check_profile_deprecation("fhir-r4-v2") is None

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warn_if_compat_profile("portable-v1")
        assert len(caught) == 1
        assert issubclass(caught[0].category, DeprecationWarning)
        assert "iso8601-v2" in str(caught[0].message)

    clean = audit_v1_readiness(dict(V1_DEFAULT_PROFILES))
    assert clean["v1_ready"] is True
    assert clean["deprecations"] == []

    legacy = audit_v1_readiness({"format": "unicareos-iso8601-v1", "parsing": "fhir-r4-v2"})
    assert legacy["v1_ready"] is False
    assert len(legacy["deprecations"]) == 1
    assert legacy["deprecations"][0]["replacement"] == "iso8601-v2"


def test_wire_contract_validators_for_all_new_governance_payloads():
    # 1. DatasetManifest
    manifest = build_dataset_manifest(
        [{"patient_id": "P1", "label": 1}],
        dataset_id="ds-v1",
        dataset_version="1.0.0",
        source_snapshot_refs=("snap://1",),
        pipeline_version="pipe-1",
    )
    validate_wire_payload("dataset-manifest", manifest.to_dict())

    # 2. DriftReport
    base = build_baseline_profile([{"x": 1.0}, {"x": 2.0}], numeric_columns=("x",))
    drift = detect_drift([{"x": 1.5}, {"x": 2.5}], base)
    validate_wire_payload("drift-report", drift.to_dict())

    # 3. LabUnitConversionReceipt
    table = LabConversionTable(
        table_id="lis-1",
        table_version="1.0",
        analyte_rules=(AnalyteConversionRule("2345-7", Decimal("180.156"), canonical_unit="mmol/L"),),
    )
    receipt = LabUnitConverter(table=table).convert("90", "mg/dL", "mmol/L", analyte_code="2345-7", decimal_places=3)
    validate_wire_payload("lab-unit-receipt", receipt.to_dict())

    # 4. LinkageReport
    link_rep = link_records(
        [
            {"record_id": "R1", "patient_name": "Wang Wu", "birth_date": "1980-01-01", "gender": "M"},
            {"record_id": "R2", "patient_name": "Wang Wu", "birth_date": "1980-01-01", "gender": "M"},
        ],
        default_patient_linkage_config(),
    )
    validate_wire_payload("linkage-report", link_rep.to_dict())

    # Tampered digest fails closed
    bad = receipt.to_dict()
    bad["receipt_digest"] = "not-a-sha256"
    with pytest.raises(ValueError, match="SHA-256"):
        validate_wire_payload("lab-unit-receipt", bad)


def test_cli_validate_contract_and_audit_v1(tmp_path, capsys):
    # validate-contract PASS & FAIL
    manifest = build_dataset_manifest(
        [{"patient_id": "P1"}],
        dataset_id="ds-cli",
        dataset_version="1.0.0",
        source_snapshot_refs=("snap://1",),
        pipeline_version="pipe-1",
    )
    m_path = tmp_path / "manifest.json"
    m_path.write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    assert cli_main(["validate-contract", "dataset-manifest", str(m_path)]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps({"contract_version": "wrong"}), encoding="utf-8")
    assert cli_main(["validate-contract", "dataset-manifest", str(bad_path)]) == 2
    assert json.loads(capsys.readouterr().out)["valid"] is False

    # audit-v1 PASS & STRICT FAIL
    prof_path = tmp_path / "profiles.json"
    prof_path.write_text(json.dumps({"parsing": "unicareos-standardization-v1"}), encoding="utf-8")
    assert cli_main(["audit-v1", str(prof_path), "--strict"]) == 2
    audit_out = json.loads(capsys.readouterr().out)
    assert audit_out["v1_ready"] is False
