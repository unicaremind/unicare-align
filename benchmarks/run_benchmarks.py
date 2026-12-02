"""Zero-dependency throughput and peak-memory benchmark suite for unicare-align.

Usage:
    PYTHONPATH=src python benchmarks/run_benchmarks.py --scale 0.2
    PYTHONPATH=src python benchmarks/run_benchmarks.py --scale 1.0
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import sys
import time
import tracemalloc
from typing import Any, Callable

from unicare_align import (
    ColumnQualitySpec,
    DatasetQualitySpec,
    QualityAccumulator,
    build_baseline_profile,
    default_patient_linkage_config,
    deidentify_batch,
    detect_drift,
    fhir_to_omop,
    hl7v2_to_fhir,
    link_records,
    parse_hl7v2_ordered,
    patient_grouped_split,
    pipl_clinical_policy,
)

SAMPLE_HL7 = "\r".join([
    "MSH|^~\\&|HIS|HOSP|LAB|HOSP|20261108100000+0800||ORU^R01|MSG1|P|2.5",
    "PID|1||P10001^^^HOSP^MR||ZHANG^SAN||19850615|M",
    "PV1|1|I|||||||||||||||||V10001",
    "OBR|1|PL1|FL1|24323-8^CMP^LN|||20261108093000+0800|||||||||||||||20261108100000+0800|||F",
    "OBX|1|NM|2345-7^Glucose^LN||6.1|mmol/L^mmol/L^UCUM|3.9-6.1|N|||F|||20261108093000+0800",
    "DG1|1|I10|E11.9^T2DM^I10||20261108100000+0800",
])


def _bench(name: str, count: int, fn: Callable[[], Any]) -> dict[str, Any]:
    tracemalloc.start()
    t0 = time.perf_counter()
    fn()
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "benchmark": name,
        "count": count,
        "elapsed_ms": round(elapsed * 1000.0, 2),
        "items_per_sec": round(count / max(elapsed, 1e-9), 1),
        "peak_memory_mb": round(peak / (1024 * 1024), 3),
    }


def run_all(scale: float = 1.0) -> list[dict[str, Any]]:
    n_qual = max(500, int(50_000 * scale))
    n_deid = max(200, int(20_000 * scale))
    n_drift = max(200, int(20_000 * scale))
    n_split = max(200, int(20_000 * scale))
    n_link = max(100, int(2_000 * scale))
    n_hl7 = max(50, int(2_000 * scale))

    results: list[dict[str, Any]] = []

    # 1. Streaming QualityAccumulator
    spec = DatasetQualitySpec(
        columns=(
            ColumnQualitySpec("patient_id", required=True, unique=True),
            ColumnQualitySpec("glucose", min_value=1.0, max_value=35.0),
        ),
        freshness_column="updated_at",
        freshness_threshold_seconds=3600,
    )
    now_dt = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

    def _run_qual() -> None:
        acc = QualityAccumulator(spec, max_unique_tracked=10_000)
        chunk_sz = 1000
        for start in range(0, n_qual, chunk_sz):
            chunk = [
                {"patient_id": f"P{i}", "glucose": 5.0 + (i % 10) * 0.2, "updated_at": "2026-11-08T11:45:00Z"}
                for i in range(start, min(start + chunk_sz, n_qual))
            ]
            acc.update(chunk)
        acc.finalize(now=now_dt, strict_determinism=True)

    results.append(_bench("quality_accumulator_streaming", n_qual, _run_qual))

    # 2. De-identification batch
    deid_rows = [
        {"patient_id": f"P{i}", "patient_name": f"Patient {i}", "phone": f"138{i:08d}", "birth_date": "1985-06-15", "age": 40 + (i % 55)}
        for i in range(n_deid)
    ]
    policy = pipl_clinical_policy()
    results.append(
        _bench(
            "deidentify_batch_pipl",
            n_deid,
            lambda: deidentify_batch(deid_rows, policy, secret="bench-secret-key-2026", tenant_id="hosp-bench"),
        )
    )

    # 3. Drift detection
    drift_rows = [{"glucose": 5.0 + (i % 50) * 0.1, "dept": "IM" if i % 2 == 0 else "ENDO"} for i in range(n_drift)]
    baseline = build_baseline_profile(drift_rows[:1000], numeric_columns=("glucose",), categorical_columns=("dept",))
    results.append(_bench("detect_drift_numeric_cat", n_drift, lambda: detect_drift(drift_rows, baseline)))

    # 4. Patient-grouped split
    split_rows = [{"record_id": f"R{i}", "patient_id": f"P{i // 4}"} for i in range(n_split)]
    results.append(_bench("patient_grouped_split", n_split, lambda: patient_grouped_split(split_rows)))

    # 5. Blocked EMPI linkage
    link_rows = [
        {"record_id": f"R{i}", "patient_name": f"Zhang {i % 500}", "birth_date": f"198{i % 10}-0{(i % 9) + 1}-15", "gender": "M" if i % 2 == 0 else "F"}
        for i in range(n_link)
    ]
    cfg = default_patient_linkage_config()
    results.append(_bench("empi_linkage_blocked", n_link, lambda: link_records(link_rows, cfg)))

    # 6. HL7 -> FHIR -> OMOP pipeline
    def _run_hl7_omop() -> None:
        for _ in range(n_hl7):
            fhir = hl7v2_to_fhir(parse_hl7v2_ordered(SAMPLE_HL7))
            fhir_to_omop(fhir)

    results.append(_bench("hl7_to_fhir_to_omop", n_hl7, _run_hl7_omop))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Run unicare-align performance benchmarks")
    parser.add_argument("--scale", type=float, default=0.2, help="Workload scale factor (default: 0.2)")
    args = parser.parse_args()
    report = {"scale": args.scale, "results": run_all(scale=args.scale)}
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
