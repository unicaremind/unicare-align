import pytest

from unicare_align import (
    BaselineProfile,
    build_baseline_profile,
    compute_jsd,
    compute_psi,
    detect_drift,
)


def _reference_rows():
    return [
        {"glucose": 4.5 + (i % 20) * 0.1, "gender": "female" if i % 2 == 0 else "male", "code_conf": "high"}
        for i in range(100)
    ]


def test_baseline_profile_round_trip_and_no_drift_on_identical_batch():
    rows = _reference_rows()
    baseline = build_baseline_profile(
        rows,
        numeric_columns=("glucose",),
        categorical_columns=("gender",),
        unmapped_columns=("code_conf",),
        profile_id="lab-baseline-1",
    )
    restored = BaselineProfile.from_dict(baseline.to_dict())
    assert restored == baseline
    assert len(baseline.profile_digest) == 64

    report = detect_drift(rows, restored)
    assert report.status == "OK"
    assert report.observed_row_count == 100
    assert all(col.status == "OK" for col in report.columns)


def test_detect_drift_flags_numeric_shift_unseen_codes_and_unmapped_surge():
    baseline = build_baseline_profile(
        _reference_rows(),
        numeric_columns=("glucose",),
        categorical_columns=("gender",),
        unmapped_columns=("code_conf",),
        profile_id="lab-baseline-1",
    )
    # Simulate HIS unit change (mmol/L -> mg/dL, x18), new code value, and 40% code-map misses
    drifted = [
        {
            "glucose": (4.5 + (i % 20) * 0.1) * 18.0,
            "gender": "NEW_CODE" if i % 2 == 0 else "male",
            "code_conf": "check" if i < 40 else "high",
        }
        for i in range(100)
    ]
    report = detect_drift(drifted, baseline)
    assert report.status == "ALERT"
    by_col = {c.column: c for c in report.columns}
    assert by_col["glucose"].status == "ALERT"
    assert by_col["glucose"].metric_value > 0.25
    assert by_col["gender"].status == "ALERT"
    assert by_col["gender"].details["unseen_categories"] == ["NEW_CODE"]
    assert by_col["code_conf"].status == "ALERT"
    assert by_col["code_conf"].metric_value == pytest.approx(0.4, abs=1e-6)


def test_empty_observed_batch_fails_closed_with_alert():
    baseline = build_baseline_profile(_reference_rows(), numeric_columns=("glucose",))
    report = detect_drift([], baseline)
    assert report.status == "ALERT"
    assert report.observed_row_count == 0


def test_psi_and_jsd_bounds():
    assert compute_psi([0.5, 0.5], [0.5, 0.5]) == 0.0
    assert compute_jsd({"a": 0.5, "b": 0.5}, {"a": 0.5, "b": 0.5}) == 0.0
    assert compute_jsd({"a": 1.0}, {"b": 1.0}) == pytest.approx(1.0, abs=1e-6)
    with pytest.raises(ValueError):
        compute_psi([0.5], [0.5, 0.5])
