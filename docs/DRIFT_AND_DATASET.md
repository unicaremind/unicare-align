# Data Drift Detection & AI-Ready Dataset Contracts

## 1. Deterministic Data Drift (`unicare_align.drift`)

`build_baseline_profile` compiles a serializable `BaselineProfile` from a
reference dataset. `detect_drift` compares a new batch against that baseline
and returns a `DriftReport` (`OK` / `WARN` / `ALERT`):

- **Numeric columns**: quantile-binned Population Stability Index (**PSI**),
  median (`p50`) / `p90` shift, and null-rate delta.
- **Categorical / coded columns**: base-2 Jensen-Shannon Divergence (**JSD**,
  bounded in `[0.0, 1.0]`), unseen category list/rate, and null-rate delta.
- **Unmapped / confidence columns**: tracks surges in `"check"` / `"unmapped"` /
  `"unknown"` rates (for example, `CanonicalTransformer` code-map misses when a
  hospital changes lab codes).

An empty observed batch fails closed with `status="ALERT"`.

## 2. Patient-Grouped Splitting & `DatasetManifest` (`unicare_align.dataset`)

- `patient_grouped_split(records, *, group_field="patient_id", ratios=..., seed=...)`
  hashes each subject key with SHA-256 so every record for the same patient
  lands in the same split (`train` / `val` / `test`), preventing patient-level
  data leakage. Missing/blank group keys fail closed with `ValueError`.
- `build_dataset_manifest(...)` produces a PHI-free, content-addressed
  `DatasetManifest` (`dataset-manifest-0.1.0`) recording `content_digest`,
  `source_snapshot_refs`, `pipeline_version`, `deid_policy_ref`, `rules_versions`,
  aggregate `cohort_summary`, and `split_summary` for model lineage and
  regulatory documentation.
