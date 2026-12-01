"""Cross-language Golden Test Corpus verifier.

Ensures the Python reference implementation stays byte-for-byte / value-for-value
consistent with ``conformance/golden/vectors_v1.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from unicare_align import (
    canonical_digest,
    canonicalize_ucum,
    compute_date_shift_days,
    compute_jsd,
    compute_psi,
    convert_ucum,
    deterministic_date_shift,
    hl7v2_to_fhir,
    hmac_pseudonym,
    parse_hl7v2,
    patient_grouped_split,
)

CORPUS_PATH = Path(__file__).resolve().parent.parent / "conformance" / "golden" / "vectors_v1.json"


def _load_corpus() -> dict:
    return json.loads(CORPUS_PATH.read_text(encoding="utf-8"))


def test_golden_canonical_digest():
    corpus = _load_corpus()
    for case in corpus["canonical_digest"]:
        assert canonical_digest(case["input"]) == case["expected_sha256"]


def test_golden_ucum():
    corpus = _load_corpus()
    for case in corpus["ucum"]:
        assert canonicalize_ucum(case["from_unit"]) == case["expected_canonical_from"]
        res = convert_ucum(
            case["value"],
            case["from_unit"],
            case["to_unit"],
            molar_mass_g_per_mol=case.get("molar_mass_g_per_mol"),
            round_digits=case.get("round_digits"),
        )
        assert res.value == pytest.approx(case["expected_value"], rel=1e-9, abs=1e-9)
        assert res.unit == case["expected_unit"]


def test_golden_deid():
    corpus = _load_corpus()
    for case in corpus["deid"]:
        secret = case["secret"].encode("utf-8")
        tenant_id = case["tenant_id"]
        assert (
            hmac_pseudonym(
                case["subject_id"],
                secret=secret,
                tenant_id=tenant_id,
                namespace=case["namespace"],
            )
            == case["expected_pseudonym"]
        )
        shift = compute_date_shift_days(
            case["subject_id"],
            secret=secret,
            tenant_id=tenant_id,
            max_shift_days=case["max_shift_days"],
        )
        assert shift == case["expected_shift_days"]
        assert (
            deterministic_date_shift(
                case["sample_date"],
                subject_key=case["subject_id"],
                secret=secret,
                tenant_id=tenant_id,
                max_shift_days=case["max_shift_days"],
            )
            == case["expected_shifted_date"]
        )


def test_golden_patient_grouped_split():
    corpus = _load_corpus()
    case = corpus["patient_grouped_split"]
    split = patient_grouped_split(
        case["records"],
        group_field=case["group_field"],
        ratios=[tuple(item) for item in case["ratios"]],
        seed=case["seed"],
    )
    assert split.verify_no_leakage() is True
    actual = {
        name: [r["record_id"] for r in rows]
        for name, rows in split.splits.items()
    }
    assert actual == case["expected_splits"]
    assert split.split_digest == case["expected_split_digest"]


def test_golden_hl7v2_fhir_r4_v2():
    corpus = _load_corpus()
    case = corpus["hl7v2_fhir_r4_v2"]
    resources = hl7v2_to_fhir(
        parse_hl7v2(case["hl7"]),
        profile="fhir-r4-v2",
        default_timezone=case.get("default_timezone"),
    )
    assert resources == case["expected_resources"]
    assert canonical_digest(resources) == case["expected_digest"]


def test_golden_drift_metrics():
    corpus = _load_corpus()
    case = corpus["drift_metrics"]
    assert compute_psi(case["psi"]["expected"], case["psi"]["actual"]) == pytest.approx(
        case["psi"]["expected_psi"], rel=1e-9, abs=1e-9
    )
    assert compute_jsd(case["jsd"]["expected"], case["jsd"]["actual"]) == pytest.approx(
        case["jsd"]["expected_jsd"], rel=1e-9, abs=1e-9
    )
