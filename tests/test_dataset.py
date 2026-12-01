import pytest

from unicare_align import (
    DatasetManifest,
    build_dataset_manifest,
    patient_grouped_split,
)


def _clinical_records():
    rows = []
    for p in range(1, 51):
        pid = f"P{p:03d}"
        for visit in range(3):
            rows.append({
                "patient_id": pid,
                "visit_no": visit,
                "gender": "female" if p % 2 == 0 else "male",
                "age_bucket": "90+" if p > 45 else "<90",
            })
    return rows


def test_patient_grouped_split_is_deterministic_and_zero_leakage():
    rows = _clinical_records()
    s1 = patient_grouped_split(rows, group_field="patient_id", seed="cohort-2026")
    s2 = patient_grouped_split(rows, group_field="patient_id", seed="cohort-2026")

    assert s1 == s2
    assert s1.verify_no_leakage()
    assert sum(s1.record_counts.values()) == len(rows)
    assert sum(s1.group_counts.values()) == 50
    # Every patient has 3 visits, so each split record count must be 3x its group count
    for name in ("train", "val", "test"):
        assert s1.record_counts[name] == 3 * s1.group_counts[name]


def test_patient_grouped_split_fails_closed_on_missing_group_or_bad_ratios():
    with pytest.raises(ValueError, match="missing required group_field"):
        patient_grouped_split([{"patient_id": "P1"}, {"patient_id": "   "}])
    with pytest.raises(ValueError, match="sum to 1.0"):
        patient_grouped_split([{"patient_id": "P1"}], ratios=(("train", 0.7), ("test", 0.2)))


def test_dataset_manifest_round_trip_and_cohort_summary():
    rows = _clinical_records()
    split = patient_grouped_split(rows, group_field="patient_id", seed="cohort-2026")
    manifest = build_dataset_manifest(
        rows,
        dataset_id="diabetes-readmission",
        dataset_version="1.0.0",
        source_snapshot_refs=("snap://his/2026-11",),
        pipeline_version="align-0.5.0",
        deid_policy_ref="hipaa-safe-harbor@1.0.0",
        rules_versions={"deid": "deid-0.1.0", "format": "format-units-0.2.0"},
        cohort_columns=("gender", "age_bucket"),
        split_result=split,
        metadata={"purpose": "model_training"},
    )
    restored = DatasetManifest.from_dict(manifest.to_dict())
    assert restored == manifest
    assert manifest.record_count == 150
    assert manifest.cohort_summary["gender"] == {"female": 75, "male": 75}
    assert manifest.cohort_summary["age_bucket"] == {"90+": 15, "<90": 135}
    assert manifest.split_summary is not None
    assert manifest.split_summary["split_digest"] == split.split_digest
    assert len(manifest.content_digest) == 64
    assert len(manifest.manifest_digest) == 64
