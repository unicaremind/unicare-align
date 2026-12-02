"""100,000-row Synthea-style end-to-end governance benchmark & Markdown report generator.

Run:
    PYTHONPATH=src python benchmarks/synthea_style_scale_report.py --rows 100000
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import platform
import sys
import time
import tracemalloc
from typing import Any, Callable

from unicare_align import (
    CohortCriterion,
    ColumnQualitySpec,
    DatasetQualitySpec,
    QualityAccumulator,
    __version__,
    assess_privacy_risk,
    audit_subgroup_fairness,
    build_baseline_profile,
    build_cohort,
    build_dataset_manifest,
    deidentify_batch,
    detect_drift,
    patient_grouped_split,
    pipl_clinical_policy,
)


def _measure(stage: str, count: int, fn: Callable[[], Any]) -> tuple[dict[str, Any], Any]:
    tracemalloc.start()
    t0 = time.perf_counter()
    result = fn()
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "stage": stage,
        "rows": count,
        "elapsed_ms": round(elapsed * 1000.0, 2),
        "rows_per_sec": round(count / max(elapsed, 1e-9), 1),
        "peak_memory_mb": round(peak / (1024 * 1024), 2),
    }, result


def run_scale_suite(n_rows: int = 100_000) -> dict[str, Any]:
    sites = ("HOSP_A", "HOSP_B", "HOSP_C")
    age_bands = ("18-39", "40-59", "60-79", "80+")
    icd_pool = ("E11.9", "E11.65", "I10", "J18.9", "E11.21")

    rows = [
        {
            "patient_id": f"SYN-P{i // 4:06d}",
            "site": sites[i % 3],
            "age": 20 + (i % 70),
            "age_band": age_bands[(i % 70) // 20],
            "sex": "F" if i % 2 == 0 else "M",
            "icd10": icd_pool[i % 5],
            "glucose": round(4.5 + (i % 40) * 0.25, 2) if i % 20 != 0 else None,
            "updated_at": "2026-11-08T11:30:00Z",
            "label": 1 if i % 3 == 0 else 0,
        }
        for i in range(n_rows)
    ]

    metrics: list[dict[str, Any]] = []

    # 1. Streaming QualityAccumulator (10k chunks, capped cardinality)
    spec = DatasetQualitySpec(
        columns=(
            ColumnQualitySpec("patient_id", required=True, unique=True),
            ColumnQualitySpec("glucose", min_value=1.0, max_value=35.0),
        ),
        freshness_column="updated_at",
        freshness_threshold_seconds=3600,
    )
    now_dt = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

    def _stage_quality():
        acc = QualityAccumulator(spec, max_unique_tracked=50_000)
        for start in range(0, n_rows, 10_000):
            acc.update(rows[start:start + 10_000])
        return acc.finalize(now=now_dt, strict_determinism=True)

    m, _ = _measure("QualityAccumulator (streaming, 10k chunks)", n_rows, _stage_quality)
    metrics.append(m)

    # 2. Cohort inclusion/exclusion with CONSORT funnel
    criteria = [
        CohortCriterion("inc-adult", "include", "age", "ge", 18, "Adult >= 18"),
        CohortCriterion("inc-t2dm", "include", "icd10", "prefix", "E11", "T2DM (E11*)"),
    ]
    m, cohort = _measure("build_cohort (CONSORT funnel)", n_rows, lambda: build_cohort(rows, criteria))
    metrics.append(m)

    # 3. Subgroup fairness audit
    m, _ = _measure(
        "audit_subgroup_fairness",
        len(cohort.records),
        lambda: audit_subgroup_fairness(
            cohort.records, group_columns=("site", "sex"), feature_columns=("glucose",), label_column="label"
        ),
    )
    metrics.append(m)

    # 4. Pre-release k-anonymity / l-diversity privacy risk gate
    m, _ = _measure(
        "assess_privacy_risk (k=5, l=2)",
        len(cohort.records),
        lambda: assess_privacy_risk(
            cohort.records, quasi_identifiers=("site", "age_band", "sex"), sensitive_columns=("label",), min_k=5, min_l=2
        ),
    )
    metrics.append(m)

    # 5. Drift detection against 10k baseline
    baseline = build_baseline_profile(rows[:10_000], numeric_columns=("glucose",), categorical_columns=("site", "sex"))
    m, _ = _measure("detect_drift (numeric PSI + cat JSD)", n_rows, lambda: detect_drift(rows, baseline))
    metrics.append(m)

    # 6. Patient-grouped leakage-free split
    m, split = _measure("patient_grouped_split", len(cohort.records), lambda: patient_grouped_split(cohort.records))
    metrics.append(m)

    # 7. PIPL de-identification on 10k sample
    deid_sample = [
        {"patient_id": r["patient_id"], "patient_name": f"Name {idx}", "phone": f"138{idx:08d}", "birth_date": "1985-06-15", "age": r["age"]}
        for idx, r in enumerate(rows[:10_000])
    ]
    policy = pipl_clinical_policy()
    m, _ = _measure(
        "deidentify_batch (PIPL clinical, 10k sample)",
        len(deid_sample),
        lambda: deidentify_batch(deid_sample, policy, secret="scale-bench-secret-2026", tenant_id="syn-bench"),
    )
    metrics.append(m)

    # 8. PHI-free DatasetManifest
    m, _ = _measure(
        "build_dataset_manifest",
        len(cohort.records),
        lambda: build_dataset_manifest(
            cohort.records,
            dataset_id="synthea-scale-100k",
            dataset_version="1.0.0",
            source_snapshot_refs=("snap://synthea-100k",),
            pipeline_version=f"unicare-align-{__version__}",
            cohort_columns=("site", "sex"),
            split_result=split,
        ),
    )
    metrics.append(m)

    return {
        "unicare_align_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "input_rows": n_rows,
        "cohort_rows": len(cohort.records),
        "metrics": metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=100_000)
    args = parser.parse_args()
    sys.stdout.write(json.dumps(run_scale_suite(args.rows), indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
