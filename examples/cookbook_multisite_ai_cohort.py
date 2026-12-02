"""End-to-end Cookbook 2: Multi-Site AI Training Cohort Governance Pipeline.

Demonstrates a complete regulatory-ready (NMPA / FDA PCCP / EU AI Act) pipeline:
  1. Decimal-exact UCUM lab unit harmonization with externally injected table
  2. Declarative cohort inclusion/exclusion with CONSORT attrition funnel
  3. Subgroup fairness & missingness disparity audit
  4. k-anonymity / l-diversity pre-release privacy risk gate + suppression
  5. Patient-grouped leakage-free train/val/test split + DatasetManifest
"""

from __future__ import annotations

from decimal import Decimal
import json

from unicare_align import (
    AnalyteConversionRule,
    CohortCriterion,
    LabConversionTable,
    LabUnitConverter,
    audit_subgroup_fairness,
    build_cohort,
    build_dataset_manifest,
    patient_grouped_split,
    suppress_violating_records,
)


def run_cohort_cookbook() -> dict:
    raw_rows = [
        {"patient_id": f"P{i:03d}", "site": "HOSP_A" if i % 2 == 0 else "HOSP_B",
         "age": 35 + (i % 45), "age_band": "40-59" if (35 + (i % 45)) < 60 else "60+",
         "sex": "F" if i % 3 == 0 else "M", "icd10": "E11.9" if i % 5 != 0 else "I10",
         "analyte_code": "2345-7", "value": "126" if i % 2 == 0 else "7.0",
         "unit": "mg/dL" if i % 2 == 0 else "mmol/L", "label": 1 if i % 2 == 0 else 0}
        for i in range(1, 41)
    ]

    # 1. Harmonize mixed mg/dL & mmol/L glucose to mmol/L using Decimal engine
    table = LabConversionTable(
        table_id="multisite-lis-2026",
        table_version="1.0",
        analyte_rules=(AnalyteConversionRule("2345-7", Decimal("180.156"), canonical_unit="mmol/L"),),
    )
    lab_batch = LabUnitConverter(table=table).convert_batch(raw_rows, decimal_places=2, attach_receipt=False)

    # 2. Cohort inclusion/exclusion with CONSORT funnel
    cohort = build_cohort(
        lab_batch.records,
        [
            CohortCriterion("inc-adult", "include", "age", "ge", 18, "Adult >= 18"),
            CohortCriterion("inc-t2dm", "include", "icd10", "prefix", "E11", "T2DM (ICD-10 E11*)"),
        ],
        cohort_id="multisite-t2dm-2026",
    )

    # 3. Subgroup fairness audit
    fairness = audit_subgroup_fairness(
        cohort.records,
        group_columns=("site", "sex"),
        feature_columns=("value",),
        label_column="label",
    )

    # 4. Pre-release k-anonymity / l-diversity suppression
    safe_rows, suppressed, privacy_report = suppress_violating_records(
        cohort.records,
        quasi_identifiers=("age_band", "sex"),
        sensitive_columns=("label",),
        min_k=3,
        min_l=2,
    )

    # 5. Patient-grouped leakage-free split + PHI-free DatasetManifest
    split = patient_grouped_split(safe_rows, group_field="patient_id", seed="multisite-v1")
    manifest = build_dataset_manifest(
        safe_rows,
        dataset_id="multisite-t2dm-ai",
        dataset_version="1.0.0",
        source_snapshot_refs=("snap://hosp-a", "snap://hosp-b"),
        pipeline_version="unicare-align-1.4.0",
        cohort_columns=("site", "sex"),
        split_result=split,
    )
    return {
        "lab_table_digest": lab_batch.table_digest,
        "cohort_initial": cohort.initial_count,
        "cohort_final": cohort.final_count,
        "fairness_status": fairness.status,
        "privacy_suppressed": suppressed,
        "privacy_status": privacy_report.status,
        "split_counts": dict(split.record_counts),
        "manifest_digest": manifest.manifest_digest,
    }


if __name__ == "__main__":
    print(json.dumps(run_cohort_cookbook(), ensure_ascii=False, indent=2))
