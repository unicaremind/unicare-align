# Benchmarks

All benchmarks below were executed locally with pure Python (`unicare-align` v1.4.0 source, zero runtime dependencies) using [`benchmarks/synthea_style_scale_report.py`](../benchmarks/synthea_style_scale_report.py) and [`benchmarks/run_benchmarks.py`](../benchmarks/run_benchmarks.py).

## 100,000-Row Synthea-Style End-to-End Governance Pipeline

- **Runtime**: Python `3.12.14` on `macOS-26.5.1-x86_64-i386-64bit`
- **Input scale**: `100,000` synthetic clinical records (`60,000` passing CONSORT cohort inclusion)
- **Measurement**: `time.perf_counter()` wall time and `tracemalloc.get_traced_memory()` peak allocation per stage

| Pipeline Stage | Rows Processed | Wall Time (ms) | Throughput (rows/s) | Peak Memory (MB) |
| --- | ---: | ---: | ---: | ---: |
| `QualityAccumulator` (streaming, 10k chunks) | 100,000 | 835.25 | 119,724.3 | 2.58 |
| `build_cohort` (CONSORT funnel) | 100,000 | 910.14 | 109,872.8 | 34.40 |
| `audit_subgroup_fairness` | 60,000 | 52.57 | 1,141,312.7 | 1.40 |
| `assess_privacy_risk` ($k=5, l=2$) | 60,000 | 125.47 | 478,210.5 | 1.06 |
| `detect_drift` (numeric PSI + cat JSD) | 100,000 | 223.81 | 446,810.8 | 1.88 |
| `patient_grouped_split` | 60,000 | 277.31 | 216,363.8 | 18.74 |
| `deidentify_batch` (PIPL clinical, 10k sample) | 10,000 | 676.53 | 14,781.2 | 5.65 |
| `build_dataset_manifest` | 60,000 | 784.82 | 76,450.6 | 34.40 |

Key takeaways:

- **Constant-memory streaming profiling**: `QualityAccumulator` processes 100,000 rows in `0.84 s` using only `2.58 MB` peak memory.
- **Sub-second privacy, fairness & drift gates**: $k$-anonymity/$l$-diversity auditing (`125 ms`), subgroup fairness (`53 ms`), and numeric PSI + categorical JSD drift detection (`224 ms`) all run in under `250 ms` on 60k–100k rows with `< 2 MB` peak memory.
- **Zero C-extension / JVM startup overhead**: all figures are pure Python stdlib without `numpy`, `pandas`, or `pyarrow`.

## Micro-Benchmark Suite (`run_benchmarks.py --scale 0.2`)

| Benchmark | Items | Wall Time (ms) | Throughput (items/s) | Peak Memory (MB) |
| --- | ---: | ---: | ---: | ---: |
| `quality_accumulator_streaming` | 10,000 | 110.34 | 90,632.3 | 1.35 |
| `deidentify_batch_pipl` | 4,000 | 286.91 | 13,941.9 | 2.27 |
| `detect_drift_numeric_cat` | 4,000 | 5.27 | 759,643.9 | 0.08 |
| `patient_grouped_split` | 4,000 | 18.83 | 212,403.5 | 0.81 |
| `empi_linkage_blocked` | 400 | 62.33 | 6,417.4 | 1.16 |
| `hl7_to_fhir_to_omop` | 400 | 196.09 | 2,039.9 | 0.03 |

## Reproduce Locally

```bash
# 100,000-row Synthea-style end-to-end scale report
PYTHONPATH=src python benchmarks/synthea_style_scale_report.py --rows 100000

# Micro-benchmark suite (use --scale 1.0 for full scale)
PYTHONPATH=src python benchmarks/run_benchmarks.py --scale 0.2
```
