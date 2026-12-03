"""Unit tests for zero-dependency EDF / EDF+ physiological waveform de-identification."""

from __future__ import annotations

import pytest

from unicare_align import (
    build_edf_bytes,
    deidentify_edf_bytes,
    parse_edf_header,
)


def test_parse_and_deidentify_edf_preserves_waveform_bytes_and_scrubs_phi():
    samples = b"\x10\x20\x30\x40\x50\x60\x70\x80" * 16
    raw = build_edf_bytes(
        patient_id_field="PAT_9981 F 12-APR-1985 ZHANG_WEI",
        recording_id_field="Startdate 01-NOV-2026 ADM_007 TECH_CHEN GE_MAC5500",
        start_date="01.11.26",
        signal_labels=("ECG II", "ECG V1", "PLETH"),
        sample_payload=samples,
    )

    hdr = parse_edf_header(raw)
    assert hdr.version == "0"
    assert hdr.num_signals == 3
    assert hdr.signal_labels == ("ECG II", "ECG V1", "PLETH")
    assert hdr.header_bytes == 256 + 3 * 256

    res = deidentify_edf_bytes(
        raw,
        secret="unit-test-secret-32-bytes-long!!",
        tenant_id="hospital-cardio",
    )
    # Determinism across repeated runs
    res2 = deidentify_edf_bytes(
        raw,
        secret="unit-test-secret-32-bytes-long!!",
        tenant_id="hospital-cardio",
    )
    assert res.deidentified_bytes == res2.deidentified_bytes
    assert res.output_digest == res2.output_digest

    # PHI completely scrubbed from output binary and receipt
    deid_ascii = res.deidentified_bytes[: hdr.header_bytes].decode("ascii", errors="ignore")
    for phi in ("ZHANG_WEI", "PAT_9981", "12-APR-1985", "TECH_CHEN", "ADM_007", "GE_MAC5500"):
        assert phi not in deid_ascii
        assert phi not in str(res.to_dict())

    # Signal headers + raw waveform sample bytes preserved bit-for-bit
    assert res.deidentified_bytes[256:] == raw[256:]
    assert res.deidentified_bytes[hdr.header_bytes :] == samples

    # De-identified EDF re-parses cleanly
    deid_hdr = parse_edf_header(res.deidentified_bytes)
    assert deid_hdr.signal_labels == ("ECG II", "ECG V1", "PLETH")
    assert deid_hdr.patient_id_raw.startswith(res.pseudonymized_patient_id)
    assert " F X X" in deid_hdr.patient_id_raw
    assert deid_hdr.start_date == res.shifted_start_date


def test_edf_fail_closed_on_truncated_or_empty_tenant():
    with pytest.raises(ValueError, match="too short"):
        parse_edf_header(b"0       short")

    raw = build_edf_bytes()
    with pytest.raises(ValueError, match="tenant_id"):
        deidentify_edf_bytes(raw, secret="unit-test-secret-32-bytes-long!!", tenant_id="")
