"""Tests for v1.3.0: privacy_risk (k-anonymity/l-diversity), cohort CONSORT funnel, and multi-site baseline comparison."""

from __future__ import annotations

import json
import pytest

from unicare_align import (
    COHORT_RULES_VERSION,
    PRIVACY_RISK_RULES_VERSION,
    CohortCriterion,
    assess_privacy_risk,
    build_baseline_profile,
    build_cohort,
    compare_site_baselines,
    suppress_violating_records,
)
from unicare_align.cli import main as cli_main


# ---------------------------------------------------------------------------
# 1. Privacy risk gate (k-anonymity & l-diversity)
# ---------------------------------------------------------------------------


def test_privacy_risk_k_anonymity_l_diversity_and_suppression():
    rows = (
        # Safe class: size=3, 2 distinct diagnoses -> passes k=3, l=2
        [{"age_band": "40-49", "sex": "F", "dx": "E11"},
         {"age_band": "40-49", "sex": "F", "dx": "E11"},
         {"age_band": "40-49", "sex": "F", "dx": "I10"}]
        # Violating class 1: size=1 -> fails k=3 and l=2
        + [{"age_band": "90+", "sex": "M", "dx": "C50"}]
        # Violating class 2: size=3, only 1 distinct diagnosis -> passes k=3, fails l=2
        + [{"age_band": "50-59", "sex": "M", "dx": "J18"} for _ in range(3)]
    )
    rep = assess_privacy_risk(rows, quasi_identifiers=("age_band", "sex"), sensitive_columns=("dx",), min_k=3, min_l=2)
    assert rep.rules_version == PRIVACY_RISK_RULES_VERSION
    assert rep.status == "FAIL"
    assert rep.min_k == 1
    assert rep.k_violating_classes == 1
    assert rep.l_violating_classes == 2
    assert rep.reidentification_risk_max == 1.0
    # PHI-free receipt: raw quasi-identifier values not leaked in violating_classes
    assert "90+" not in json.dumps(rep.to_dict())

    retained, suppressed, post = suppress_violating_records(
        rows, quasi_identifiers=("age_band", "sex"), sensitive_columns=("dx",), min_k=3, min_l=2
    )
    assert len(retained) == 3
    assert suppressed == 4
    assert post.status == "PASS"
    assert post.min_k == 3
    assert post.min_l["dx"] == 2


# ---------------------------------------------------------------------------
# 2. Declarative cohort inclusion/exclusion & CONSORT attrition funnel
# ---------------------------------------------------------------------------


def test_cohort_inclusion_exclusion_and_consort_funnel():
    records = [
        {"patient_id": "P1", "age": 55, "icd10": "E11.9", "pregnant": False},
        {"patient_id": "P1", "age": 55, "icd10": "E11.65", "pregnant": False},
        {"patient_id": "P2", "age": 16, "icd10": "E11.9", "pregnant": False},   # excluded by age >= 18
        {"patient_id": "P3", "age": 32, "icd10": "E11.9", "pregnant": True},    # excluded by pregnancy
        {"patient_id": "P4", "age": 60, "icd10": "I10", "pregnant": False},     # excluded by icd10 prefix E11
    ]
    criteria = [
        CohortCriterion("inc-adult", "include", "age", "ge", 18, "Adult patients (age >= 18)"),
        CohortCriterion("inc-t2dm", "include", "icd10", "prefix", "E11", "Type 2 diabetes (ICD-10 E11*)"),
        CohortCriterion("exc-preg", "exclude", "pregnant", "eq", True, "Exclude pregnancy"),
    ]
    res = build_cohort(records, criteria, cohort_id="t2dm-2026")
    assert res.rules_version == COHORT_RULES_VERSION
    assert res.initial_count == 5
    assert res.initial_patient_count == 4
    assert res.final_count == 2
    assert res.final_patient_count == 1
    assert [s.removed_count for s in res.attrition_funnel] == [1, 1, 1]
    assert [s.remaining_patient_count for s in res.attrition_funnel] == [3, 2, 1]


# ---------------------------------------------------------------------------
# 3. Multi-site baseline comparison without exchanging raw rows
# ---------------------------------------------------------------------------


def test_compare_site_baselines_detects_unit_or_schema_mismatch():
    site_a = build_baseline_profile(
        [{"glucose": 5.2, "dept": "IM"}, {"glucose": 5.6, "dept": "IM"}, {"glucose": 6.0, "dept": "ENDO"}],
        numeric_columns=("glucose",),
        categorical_columns=("dept",),
        profile_id="site-a",
    )
    # Site B accidentally reports glucose in mg/dL (~100) instead of mmol/L (~5.5)!
    site_b = build_baseline_profile(
        [{"glucose": 95.0, "dept": "IM"}, {"glucose": 102.0, "dept": "IM"}, {"glucose": 110.0, "dept": "CARD"}],
        numeric_columns=("glucose",),
        categorical_columns=("dept",),
        profile_id="site-b",
    )
    comp = compare_site_baselines({"HOSP_A": site_a, "HOSP_B": site_b})
    assert comp.status == "ALERT"
    assert len(comp.pairs) == 1
    glu_diff = next(d for d in comp.pairs[0].column_diffs if d["column"] == "glucose")
    assert glu_diff["status"] == "ALERT"


# ---------------------------------------------------------------------------
# 4. CLI privacy-risk & cohort commands
# ---------------------------------------------------------------------------


def test_cli_privacy_risk_and_cohort(tmp_path, capsys):
    rows_path = tmp_path / "rows.json"
    rows_path.write_text(json.dumps([
        {"patient_id": "P1", "age": 45, "sex": "F", "dx": "E11"},
        {"patient_id": "P2", "age": 15, "sex": "M", "dx": "E11"},
    ]), encoding="utf-8")

    assert cli_main(["privacy-risk", str(rows_path), "--qi", "sex", "--min-k", "2", "--fail-on-violation"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "FAIL"

    crit_path = tmp_path / "crit.json"
    crit_path.write_text(json.dumps([
        {"criterion_id": "c1", "kind": "include", "field": "age", "op": "ge", "value": 18}
    ]), encoding="utf-8")
    assert cli_main(["cohort", str(rows_path), "--criteria", str(crit_path)]) == 0
    assert json.loads(capsys.readouterr().out)["final_count"] == 1
