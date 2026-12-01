from datetime import date, datetime, timezone
import pytest

from unicare_align import (
    DeidFieldRule,
    DeidPolicy,
    bucket_age,
    compute_date_shift_days,
    deidentify_batch,
    deidentify_record,
    deterministic_date_shift,
    hipaa_safe_harbor_policy,
    hmac_pseudonym,
    mask_identifier,
    pipl_clinical_policy,
)

SECRET = b"0123456789abcdef0123456789abcdef"
OTHER_SECRET = b"fedcba9876543210fedcba9876543210"


def test_hmac_pseudonym_is_deterministic_and_tenant_and_key_scoped():
    p1 = hmac_pseudonym("P1001", secret=SECRET, tenant_id="hospital-a", namespace="patient")
    p2 = hmac_pseudonym("P1001", secret=SECRET, tenant_id="hospital-a", namespace="patient")
    p_other_tenant = hmac_pseudonym("P1001", secret=SECRET, tenant_id="hospital-b", namespace="patient")
    p_other_ns = hmac_pseudonym("P1001", secret=SECRET, tenant_id="hospital-a", namespace="mrn")
    p_other_key = hmac_pseudonym("P1001", secret=OTHER_SECRET, tenant_id="hospital-a", namespace="patient")

    assert p1 == p2
    assert len(p1) == 32
    assert p1 != p_other_tenant
    assert p1 != p_other_ns
    assert p1 != p_other_key


def test_hmac_pseudonym_fails_closed_on_weak_secret_or_blank_inputs():
    with pytest.raises(ValueError, match="16 bytes"):
        hmac_pseudonym("P1", secret=b"short", tenant_id="t1")
    with pytest.raises(ValueError, match="tenant_id"):
        hmac_pseudonym("P1", secret=SECRET, tenant_id="   ")
    with pytest.raises(ValueError, match="non-empty"):
        hmac_pseudonym("", secret=SECRET, tenant_id="t1")


def test_deterministic_date_shift_preserves_clinical_interval_and_is_nonzero():
    days = compute_date_shift_days("P1001", secret=SECRET, tenant_id="t1", max_shift_days=90)
    assert -90 <= days <= 90 and days != 0

    admit = deterministic_date_shift("2026-03-01", subject_key="P1001", secret=SECRET, tenant_id="t1", max_shift_days=90)
    discharge = deterministic_date_shift("2026-03-06", subject_key="P1001", secret=SECRET, tenant_id="t1", max_shift_days=90)
    assert (date.fromisoformat(discharge) - date.fromisoformat(admit)).days == 5
    assert admit != "2026-03-01"

    ts_z = deterministic_date_shift("2026-03-01T08:30:00Z", subject_key="P1001", secret=SECRET, tenant_id="t1", max_shift_days=90)
    assert ts_z.endswith("Z")
    ts_offset = deterministic_date_shift("2026-03-01T08:30:00+08:00", subject_key="P1001", secret=SECRET, tenant_id="t1", max_shift_days=90)
    assert ts_offset.endswith("+08:00")
    assert deterministic_date_shift(datetime(2026, 3, 1, 8, 30, tzinfo=timezone.utc), subject_key="P1001", secret=SECRET, tenant_id="t1", max_shift_days=90).tzinfo == timezone.utc


def test_bucket_age_and_mask_identifier():
    assert bucket_age(89) == 89
    assert bucket_age(90) == "90+"
    assert bucket_age(95.0) == "90+"
    assert bucket_age(None) is None
    with pytest.raises(ValueError):
        bucket_age(-1)
    with pytest.raises(ValueError):
        bucket_age(True)

    assert mask_identifier("13812345678", keep_prefix=3, keep_suffix=4) == "138****5678"
    assert mask_identifier("1234", keep_prefix=2, keep_suffix=2) == "****"
    assert mask_identifier(None) is None


def test_hipaa_and_pipl_policies_preserve_intervals_and_leave_no_secret_in_receipt():
    raw = {
        "patient_id": "P1001",
        "patient_name": "Jane Doe",
        "ssn": "123-45-6789",
        "phone": "13812345678",
        "address": "123 Main St",
        "admission_date": "2026-03-01",
        "discharge_date": "2026-03-05",
        "age": 92,
        "lab_glucose_mmol": 5.4,
    }
    hipaa = deidentify_record(raw, hipaa_safe_harbor_policy(), secret=SECRET, tenant_id="hosp-1")
    assert "patient_name" not in hipaa.record
    assert "ssn" not in hipaa.record
    assert "phone" not in hipaa.record
    assert hipaa.record["patient_id"] != "P1001"
    assert hipaa.record["age"] == "90+"
    assert hipaa.record["lab_glucose_mmol"] == 5.4
    assert (date.fromisoformat(hipaa.record["discharge_date"]) - date.fromisoformat(hipaa.record["admission_date"])).days == 4
    assert SECRET.decode() not in str(hipaa)
    # Input record must not be mutated
    assert raw["patient_name"] == "Jane Doe"

    pipl = deidentify_record(raw, pipl_clinical_policy(), secret=SECRET, tenant_id="hosp-1")
    assert pipl.record["phone"] == "138****5678"
    assert pipl.record["address"] == "[REDACTED]"
    assert "patient_name" not in pipl.record


def test_deidentify_batch_and_missing_subject_fails_closed():
    policy = DeidPolicy("custom", "1.0.0", (DeidFieldRule("visit_date", "date_shift"),), subject_id_field="patient_id")
    with pytest.raises(ValueError, match="subject_id"):
        deidentify_record({"visit_date": "2026-03-01"}, policy, secret=SECRET, tenant_id="t1")

    batch = deidentify_batch(
        [
            {"patient_id": "P1", "visit_date": "2026-03-01"},
            {"patient_id": "P2", "visit_date": "2026-03-01"},
        ],
        policy,
        secret=SECRET,
        tenant_id="t1",
    )
    assert len(batch.records) == 2
    assert batch.actions_counts == {"date_shift": 2}
    assert len(batch.input_digest) == 64 and len(batch.output_digest) == 64
    assert batch.input_digest != batch.output_digest
