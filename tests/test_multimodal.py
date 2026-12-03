"""Tests for unified multimodal clinical de-identification & compliance packaging."""

from __future__ import annotations

import base64
import json

import pytest

from unicare_align import (
    MULTIMODAL_RULES_VERSION,
    build_dicom_part10_bytes,
    hmac_pseudonym,
    run_multimodal_deid_pipeline,
)
from unicare_align.cli import main as cli_main


def _sample_dicom_bytes(patient_id: str = "PAT-001") -> bytes:
    return build_dicom_part10_bytes(
        {
            (0x0010, 0x0010): ("PN", "ZHANG^SAN"),
            (0x0010, 0x0020): ("LO", patient_id),
            (0x0020, 0x000D): ("UI", "1.2.840.10008.5.1.4.1.1.2.1001"),
            (0x0020, 0x000E): ("UI", "1.2.840.10008.5.1.4.1.1.2.1002"),
            (0x0008, 0x0018): ("UI", "1.2.840.10008.5.1.4.1.1.2.1003"),
        }
    )


def test_multimodal_pipeline_cross_modality_consistency_and_determinism() -> None:
    secret = "multimodal-hospital-secret-2026"
    tenant = "hospital-alpha"
    dcm = _sample_dicom_bytes("PAT-001")

    structured = [
        {"patient_id": "PAT-001", "name": "张三", "age": 45, "gender": "M", "diagnosis": "E11"},
        {"patient_id": "PAT-002", "name": "李四", "age": 46, "gender": "M", "diagnosis": "I10"},
    ]
    notes = [
        {
            "record_id": "NOTE-1",
            "patient_id": "PAT-001",
            "text": "主诉：口渴多饮3个月。患者姓名：张三，手机13800138000。\n出院诊断：2型糖尿病。",
        }
    ]
    dicoms = [{"asset_id": "CT-001", "patient_id": "PAT-001", "dicom_bytes": dcm}]

    pkg1 = run_multimodal_deid_pipeline(
        secret=secret,
        tenant_id=tenant,
        structured_records=structured,
        clinical_notes=notes,
        dicom_assets=dicoms,
        policy="pipl-clinical",
        quasi_identifiers=("gender",),
        sensitive_columns=("diagnosis",),
        min_k=2,
        min_l=2,
        package_id="cohort-mm-001",
    )
    pkg2 = run_multimodal_deid_pipeline(
        secret=secret,
        tenant_id=tenant,
        structured_records=structured,
        clinical_notes=notes,
        dicom_assets=dicoms,
        policy="pipl-clinical",
        quasi_identifiers=("gender",),
        sensitive_columns=("diagnosis",),
        min_k=2,
        min_l=2,
        package_id="cohort-mm-001",
    )

    assert pkg1.rules_version == MULTIMODAL_RULES_VERSION
    assert pkg1.package_digest == pkg2.package_digest

    # Cross-modality referential pseudonym parity
    expected_pseudo = hmac_pseudonym("PAT-001", secret=secret, tenant_id=tenant, namespace="patient")
    assert pkg1.structured_records[0]["patient_id"] == expected_pseudo
    assert pkg1.notes[0].patient_pseudonym == expected_pseudo
    assert pkg1.dicom_assets[0].patient_pseudonym == expected_pseudo

    # Text PII redacted + RAG chunks produced without raw PII
    assert "13800138000" not in pkg1.notes[0].redacted_text
    assert "张三" not in pkg1.notes[0].redacted_text
    assert len(pkg1.notes[0].chunks) >= 2
    assert all("13800138000" not in c["text"] for c in pkg1.notes[0].chunks)

    # DICOM UIDs remapped to 2.25.<int>
    assert all(v.startswith("2.25.") for v in pkg1.dicom_assets[0].uid_map.values())

    # Post-deid privacy risk gate passed
    assert pkg1.privacy_risk is not None
    assert pkg1.privacy_risk.status == "PASS"

    # Zero secret leakage in serialized package
    serialized = json.dumps(pkg1.to_dict(), ensure_ascii=False)
    assert secret not in serialized


def test_multimodal_pipeline_fails_closed_on_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="16 bytes"):
        run_multimodal_deid_pipeline(secret="short", tenant_id="t1")
    with pytest.raises(ValueError, match="tenant_id"):
        run_multimodal_deid_pipeline(secret="valid-secret-16-bytes!", tenant_id="")
    with pytest.raises(ValueError, match="Unsupported"):
        run_multimodal_deid_pipeline(
            secret="valid-secret-16-bytes!", tenant_id="t1", policy="unknown-policy"
        )


def test_cli_multimodal_deid_subcommand(tmp_path, capsys) -> None:
    dcm_b64 = base64.b64encode(_sample_dicom_bytes("PAT-99")).decode("ascii")
    manifest_in = tmp_path / "mm_input.json"
    manifest_in.write_text(
        json.dumps(
            {
                "structured_records": [{"patient_id": "PAT-99", "name": "王五", "gender": "F"}],
                "clinical_notes": [
                    {"record_id": "N99", "patient_id": "PAT-99", "text": "主诉：发热，手机13900139000。"}
                ],
                "dicom_assets": [{"asset_id": "MR-99", "dicom_base64": dcm_b64}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code = cli_main(
        [
            "multimodal-deid",
            str(manifest_in),
            "--tenant-id",
            "hosp-cli",
            "--secret",
            "cli-secret-at-least-16-bytes",
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rules_version"] == MULTIMODAL_RULES_VERSION
    assert len(out["structured_records"]) == 1
    assert len(out["notes"]) == 1
    assert len(out["dicom_assets"]) == 1
    assert "13900139000" not in out["notes"][0]["redacted_text"]


def test_multimodal_pipeline_four_modalities_with_edf_and_hybrid_detector() -> None:
    from unicare_align import DetectedSpan, build_edf_bytes

    class _HospitalNerDetector:
        def detect(self, text: str):
            needle = "协和医院心内科"
            idx = text.find(needle)
            if idx < 0:
                return ()
            return (
                DetectedSpan(
                    start=idx,
                    end=idx + len(needle),
                    entity_type="HOSPITAL",
                    confidence=0.95,
                    rule_id="ner:mock",
                ),
            )

    secret = "multimodal-four-modality-secret-2026"
    tenant = "hospital-beta"
    dcm = _sample_dicom_bytes("PAT-777")
    edf = build_edf_bytes(
        patient_id_field="PAT-777 M 15-MAY-1980 ZHANG_SAN",
        signal_labels=("ECG I", "ECG II", "PLETH"),
        sample_payload=b"\x10\x20\x30\x40\x50\x60",
    )
    edf_b64 = base64.b64encode(edf).decode("ascii")

    pkg = run_multimodal_deid_pipeline(
        secret=secret,
        tenant_id=tenant,
        structured_records=[{"patient_id": "PAT-777", "name": "张三", "age": 46}],
        clinical_notes=[
            {
                "record_id": "NOTE-777",
                "patient_id": "PAT-777",
                "text": "患者于协和医院心内科就诊，伴胸闷。",
            }
        ],
        dicom_assets=[{"asset_id": "CT-777", "dicom_bytes": dcm}],
        edf_assets=[{"asset_id": "ECG-777", "edf_base64": edf_b64}],
        extra_detectors=(_HospitalNerDetector(),),
        min_confidence=0.8,
        package_id="four-modality-v2",
    )

    expected_pseudo = hmac_pseudonym("PAT-777", secret=secret, tenant_id=tenant, namespace="patient")
    assert pkg.structured_records[0]["patient_id"] == expected_pseudo
    assert pkg.notes[0].patient_pseudonym == expected_pseudo
    assert pkg.dicom_assets[0].patient_pseudonym == expected_pseudo
    assert len(pkg.edf_assets) == 1
    assert pkg.edf_assets[0].patient_pseudonym == expected_pseudo
    assert pkg.edf_assets[0].samples_bit_identical is True
    assert pkg.edf_assets[0].signal_labels == ("ECG I", "ECG II", "PLETH")
    assert "协和医院心内科" not in pkg.notes[0].redacted_text
    assert "[HOSPITAL]" in pkg.notes[0].redacted_text
    assert "edf" in pkg.modality_digests
    assert len(pkg.to_dict()["edf_assets"]) == 1
