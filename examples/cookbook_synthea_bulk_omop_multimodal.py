"""End-to-end public cookbook: Synthea-style FHIR Bulk ($export) -> OMOP CDM v5.4
+ Unified Multimodal De-Identification + Privacy Risk Gate.

Zero runtime dependencies (pure Python >= 3.11). Demonstrates how a hospital AI
engineering team can take synthetic FHIR Bulk Data NDJSON files, clinical notes,
and DICOM Part 10 headers, run deterministic cross-modality de-identification,
verify k-anonymity/l-diversity, and stream FHIR Bulk resources into OMOP CDM v5.4.

Run:
    PYTHONPATH=src python examples/cookbook_synthea_bulk_omop_multimodal.py
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from unicare_align import (
    build_dicom_part10_bytes,
    run_multimodal_deid_pipeline,
    stream_fhir_ndjson_to_omop_dir,
)


def main() -> None:
    secret = "public-synthea-demo-secret-2026!"
    tenant_id = "synthea-demo-hospital"

    # 1. Synthetic multimodal inputs (structured EHR + Chinese clinical notes + DICOM header)
    structured_records = [
        {"patient_id": "SYN-001", "name": "张三", "age": 54, "gender": "M", "diagnosis": "E11.9"},
        {"patient_id": "SYN-002", "name": "李四", "age": 52, "gender": "M", "diagnosis": "I10"},
        {"patient_id": "SYN-003", "name": "王五", "age": 58, "gender": "M", "diagnosis": "E11.9"},
        {"patient_id": "SYN-004", "name": "赵六", "age": 55, "gender": "M", "diagnosis": "I10"},
        {"patient_id": "SYN-005", "name": "钱七", "age": 51, "gender": "M", "diagnosis": "E11.9"},
    ]
    clinical_notes = [
        {
            "record_id": "NOTE-SYN-001",
            "patient_id": "SYN-001",
            "text": "主诉：口渴多饮3个月。患者姓名：张三，手机13800138000。\n出院诊断：2型糖尿病。",
        }
    ]
    dicom_bytes = build_dicom_part10_bytes(
        {
            (0x0010, 0x0010): ("PN", "ZHANG^SAN"),
            (0x0010, 0x0020): ("LO", "SYN-001"),
            (0x0020, 0x000D): ("UI", "1.2.840.10008.5.1.4.1.1.2.9001"),
            (0x0020, 0x000E): ("UI", "1.2.840.10008.5.1.4.1.1.2.9002"),
            (0x0008, 0x0018): ("UI", "1.2.840.10008.5.1.4.1.1.2.9003"),
        }
    )

    mm_pkg = run_multimodal_deid_pipeline(
        secret=secret,
        tenant_id=tenant_id,
        structured_records=structured_records,
        clinical_notes=clinical_notes,
        dicom_assets=[{"asset_id": "CT-SYN-001", "patient_id": "SYN-001", "dicom_bytes": dicom_bytes}],
        policy="pipl-clinical",
        quasi_identifiers=("gender",),
        sensitive_columns=("diagnosis",),
        min_k=5,
        min_l=2,
        package_id="synthea-multimodal-demo",
    )

    # 2. Stream synthetic FHIR Bulk Data ($export) NDJSON directory -> OMOP CDM v5.4
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fhir_dir = root / "fhir_bulk"
        omop_dir = root / "omop_cdm54"
        fhir_dir.mkdir()

        (fhir_dir / "Patient.ndjson").write_text(
            "\n".join(
                json.dumps({"resourceType": "Patient", "id": f"SYN-00{i}", "gender": "male", "birthDate": "1972-04-15"})
                for i in range(1, 6)
            )
            + "\n",
            encoding="utf-8",
        )
        (fhir_dir / "Condition.ndjson").write_text(
            "\n".join(
                json.dumps(
                    {
                        "resourceType": "Condition",
                        "id": f"COND-{i}",
                        "subject": {"reference": f"Patient/SYN-00{i}"},
                        "code": {
                            "coding": [
                                {
                                    "system": "http://hl7.org/fhir/sid/icd-10",
                                    "code": "E11.9" if i % 2 else "I10",
                                }
                            ]
                        },
                        "recordedDate": "2026-11-01",
                    }
                )
                for i in range(1, 6)
            )
            + "\n",
            encoding="utf-8",
        )

        omop_report = stream_fhir_ndjson_to_omop_dir(
            fhir_dir,
            omop_dir,
            concept_map={
                "http://hl7.org/fhir/sid/icd-10|E11.9": 201826,
                "http://hl7.org/fhir/sid/icd-10|I10": 320128,
            },
            chunk_size=2,
        )

    summary = {
        "multimodal_package_digest": mm_pkg.package_digest,
        "privacy_risk_status": mm_pkg.privacy_risk.status if mm_pkg.privacy_risk else None,
        "cross_modality_pseudonym_match": (
            mm_pkg.structured_records[0]["patient_id"]
            == mm_pkg.notes[0].patient_pseudonym
            == mm_pkg.dicom_assets[0].patient_pseudonym
        ),
        "redacted_note_preview": mm_pkg.notes[0].redacted_text,
        "omop_table_counts": omop_report.table_counts,
        "omop_manifest_digest": omop_report.manifest_digest,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
