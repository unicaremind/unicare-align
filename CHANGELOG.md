# Changelog

All notable changes to `unicare-align` are documented in this file.
This project follows [Semantic Versioning](https://semver.org/) and versions
wire contracts independently under `schemas/`.

## [Unreleased]

## [1.6.0] - 2026-12-03

### Added
- **Hybrid NER plugin protocol & PHI F2 evaluation harness** (`unicare_align.text_deid`, `text-deid-0.2.0`):
  - `DetectedSpan` and zero-dependency `PhiSpanDetector` protocol allowing external
    Presidio / Chinese medical NER / LLM detectors to union with built-in
    deterministic rules via `deidentify_text(..., extra_detectors=..., min_confidence=...)`.
  - `evaluate_text_deid()` (`GoldPhiSample`, `GoldPhiSpan`, `EntityEvalMetrics`,
    `TextDeidEvalReport`) computing PHI-free micro & per-entity Precision, Recall,
    F1, and recall-weighted F2, plus 12-note Chinese/bilingual EMR benchmark
    (`benchmarks/text_deid_eval_report.py` & `docs/TEXT_DEID_EVAL_REPORT.md`).
- **Cross-job dataset lineage DAG & recall impact tracer** (`unicare_align.dataset_lineage`, `dataset-lineage-0.1.0`):
  - `LineageNode`, `LineageEdge`, `LineageGraph`, `build_lineage_graph()`,
    `verify_lineage_graph()` (Kahn cycle check, dangling-edge check, tamper-evident
    digest), backward `trace_provenance()`, and forward consent-withdrawal /
    source-recall `trace_recall_impact()`.
- **EDF / EDF+ physiological waveform header de-identifier** (`unicare_align.edf_deid`, `edf-deid-0.1.0`):
  - Pure-stdlib `parse_edf_header()`, `deidentify_edf_bytes()`, and `build_edf_bytes()`
    for ECG/EEG/PSG binaries — deterministic patient pseudonymization and date
    shifting while preserving signal headers and raw waveform sample bytes bit-for-bit.
- **Four-modality clinical de-identification orchestrator** (`unicare_align.multimodal`, `multimodal-0.2.0`):
  - Added `MultimodalEdfDeid` and `edf_assets` 4th modality (with
    `samples_bit_identical` verification and unified cross-modality pseudonym parity)
    plus `extra_detectors` / `min_confidence` hybrid PHI detection in clinical notes.
- **Streaming Parquet batch de-identification & OMOP Parquet export** (`unicare_align.arrow_bridge`, optional `[arrow]` extra):
  - `deidentify_parquet_stream()` (`ParquetDeidReport`, `parquet-deid-0.1.0`) for
    bounded-memory streaming Parquet de-identification.
  - `stream_fhir_ndjson_to_omop_parquet()` streaming FHIR Bulk `$export` NDJSON
    directly into per-table OMOP CDM v5.4 Parquet files with identical
    `manifest_digest` parity against NDJSON output.

### Fixed
- **Cross-Python (3.11–3.13) float & regex determinism**: switched float mean
  accumulations in `cleaning.py` and `quality.py` to `math.fsum(...) / len(...)`
  so Python 3.11 matches Python 3.12+ Neumaier summation bit-for-bit, and
  normalized Python 3.13's `re.PatternError` alias in legacy pin tests.
- **CJK-adjacent email boundary detection**: replaced `\b` anchors in
  `text_deid._RE_EMAIL` with ASCII lookarounds so emails immediately adjacent to
  Chinese characters (e.g. `联系邮箱user@example.org。`) are reliably redacted.
- **Packaging**: removed duplicate `[project.scripts]` table in `pyproject.toml`.

## [1.5.0] - 2026-12-03

### Added
- **Unified multimodal clinical de-identification orchestrator** (`unicare_align.multimodal`):
  `run_multimodal_deid_pipeline()` → `MultimodalDeidPackage` orchestrating
  referentially consistent structured (PIPL/HIPAA), unstructured clinical note
  (redaction + section-aware RAG chunking), and DICOM Part 10 header (PS3.15
  `2.25.<int>` UID remapping) de-identification with optional post-deid
  $k$-anonymity/$l$-diversity check and unified `package_digest`, plus CLI
  `multimodal-deid`.
- **Streaming FHIR Bulk Data (`$export`) → OMOP CDM v5.4 ETL & Parquet writer**:
  - `unicare_align.omop_bulk`: `stream_fhir_ndjson_to_omop_dir()` streaming
    FHIR Bulk `.ndjson` files/directories in bounded memory into 6 per-table
    OMOP CDM v5.4 `.ndjson` outputs with streaming SHA-256 `table_digests` and
    `manifest_digest`, plus CLI `bulk-fhir-to-omop`.
  - `unicare_align.arrow_bridge`: optional `[arrow]` `write_omop_parquet()`
    helper exporting non-empty OMOP tables to `.parquet`.
- **Cross-language Golden Corpus CI, 100k benchmarks & docs site**:
  - Zero-dependency Node.js Golden Corpus verifier (`conformance/golden/verify_golden.mjs`)
    wired into `.github/workflows/ci.yml`.
  - 100,000-row Synthea-style end-to-end scale report (`benchmarks/synthea_style_scale_report.py`
    and `docs/BENCHMARKS.md`) and HuggingFace/RAG loader cookbook (`examples/cookbook_huggingface_rag_loader.py`).
  - GitHub Pages MkDocs Material workflow (`.github/workflows/docs.yml`, `mkdocs.yml`, `docs/index.md`)
    and GitHub Issue/PR templates.

## [1.4.0] - 2026-12-02

### Added
- **Pre-release privacy risk gate** (`unicare_align.privacy_risk`):
  `assess_privacy_risk()` ($k$-anonymity & $l$-diversity with PHI-free hashed
  equivalence-class receipts) and `suppress_violating_records()`, plus CLI
  `privacy-risk --fail-on-violation`.
- **Declarative clinical cohort engine** (`unicare_align.cohort`):
  `build_cohort()` & `CohortCriterion` with sequential CONSORT-style
  record-level and patient-level attrition funnel, plus CLI `cohort`.
- **Multi-site federated baseline comparison** (`unicare_align.drift`):
  `compare_site_baselines()` comparing multiple hospitals' `BaselineProfile`
  snapshots without exchanging raw patient rows.
- **OMOP CDM v5.4 mapper, optional Arrow bridge & benchmarks**:
  - `unicare_align.omop`: `fhir_to_omop()` mapping FHIR R4 resources/Bundles
    into OMOP CDM v5.4 (`person`, `visit_occurrence`, `condition_occurrence`,
    `measurement`, `drug_exposure`, `procedure_occurrence`) with deterministic
    63-bit surrogate IDs and optional external `concept_map`, plus CLI `fhir-to-omop`.
  - `unicare_align.arrow_bridge`: zero-required-dep columnar streaming bridge
    (`profile_arrow`, `detect_drift_arrow`, `deidentify_arrow`, `split_arrow`).
  - `benchmarks/run_benchmarks.py`: zero-dependency throughput & peak-memory
    benchmark harness.

## [1.2.0] - 2026-12-01

### Added
- **FHIR R4 Bundle & NDJSON streaming** (`unicare_align.fhir_bundle`):
  `build_fhir_bundle()` (`collection`/`transaction`/`batch`/`document`/`searchset`),
  `validate_fhir_bundle_references()`, `iter_fhir_ndjson()`, `write_fhir_ndjson()`,
  and CLI `hl7-to-fhir --bundle` / `--ndjson`.
- **HL7 v2 multi-OBR positional attribution & clinical segments**:
  `parse_hl7v2_ordered()` for positional `OBR` → `OBX`/`NTE` binding, plus
  `AL1` → `AllergyIntolerance` and `PR1` → `Procedure` in `fhir-r4-v2`.
- **Scale & memory guardrails**:
  `LinkageConfig.blocking_schemes` (multi-pass deduplicated blocking) and
  `max_block_size` (`LinkageReport.skipped_blocks`), plus
  `QualityAccumulator(..., max_unique_tracked=...)` high-cardinality cap.
- **Clinical free-text de-identification & section-aware chunking**:
  - `unicare_align.text_deid`: `deidentify_text()` & `is_valid_cn_id_card()`
    (GB 11643-1999 checksum-verified CN ID card, CN mobile, SSN, email,
    labeled MRN/name, dates, `custom_terms`, `placeholder`/`hmac` modes, and
    PHI-free span audit receipts).
  - `unicare_align.clinical_chunking`: `chunk_clinical_text()` bilingual
    clinical heading recognition, sentence-boundary splitting with overlap,
    and content-addressed provenance anchors.
  - CLI `deid-text` and `chunk-text` subcommands.
- **Subgroup fairness audit, CDA XML & DICOM metadata headers**:
  - `unicare_align.fairness`: `audit_subgroup_fairness()` reporting subgroup
    underrepresentation, per-feature missingness disparity, and label skew.
  - `unicare_align.cda`: XXE-safe `parse_cda_xml()` (HL7 CDA R2 / China EMR
    XML) and `cda_to_fhir_composition()`.
  - `unicare_align.dicom_meta`: pure-Python `parse_dicom_header()` (stopping
    before Pixel Data) and PS3.15-aligned `deidentify_dicom_header()` with
    deterministic `2.25.<int>` UID remapping.
  - CLI `fairness-audit`, `cda-to-fhir`, and `dicom-inspect` subcommands.

## [1.0.0] - 2026-12-01

First stable `1.0.0` release of `unicare-align` — zero-dependency,
deterministic healthcare AI data governance processing core.

### Breaking Changes
- **Default profiles switched to standard `v2` profiles** (`V1_DEFAULT_PROFILES`):
  - `standardize_record`, `render_datetime`, `format_record`, `standardize_records`, `standardize_batch` → `iso8601-v2`
  - `standardize_vitals` → `units-v2`
  - `hl7v2_to_fhir`, `records_to_fhir_observations`, `transform_to_target` → `fhir-r4-v2`
  - `clean_record`, `evaluate_record_quality` → `cleaning-v2`
  - `apply_transform_rules`, `apply_transform_rules_batch` → `transform-v2`
  - All legacy UniCareOS compatibility profiles (`unicareos-*-v1`, `portable-v1`)
    remain explicitly selectable by name and byte-for-byte pinned for replay
    (see `docs/V1_MIGRATION.md`).

### Added
- **v1.0.0 migration & contract validation**:
  - `V1_DEFAULT_PROFILES`, `DeprecationNotice`, `check_profile_deprecation`,
    `warn_if_compat_profile`, and `audit_v1_readiness` in `unicare_align.compat`.
  - Runtime wire contract validators (`validate_dataset_manifest_wire`,
    `validate_drift_report_wire`, `validate_lab_unit_receipt_wire`,
    `validate_linkage_report_wire`, and unified `validate_wire_payload`) in
    `unicare_align.contracts`.
  - CLI `validate-contract` and `audit-v1` commands plus `docs/V1_MIGRATION.md`.
  - Expanded cross-language Golden Test Corpus (`conformance/golden/vectors_v1.json`)
    covering `canonical_digest`, `ucum`, `lab_units`, `deid`,
    `patient_grouped_split`, `hl7v2_fhir_r4_v2`, `drift_metrics`, `linkage`,
    and `timeline`.
- **v0.8.0 capabilities**:
  - Deterministic EMPI record linkage engine (`unicare_align.linkage`): blocking
    keys, 6 field comparators (`exact`, `casefold_trim`, `digits_only`,
    `date_iso`, `jaro_winkler`, `token_jaccard`), veto rules, three-zone
    thresholds (`MATCH` / `CLERICAL_REVIEW` / `NON_MATCH`), Union-Find
    clustering, and auditable `LinkageReport.report_digest`.
  - Leakage-free clinical timeline engine (`unicare_align.timeline`):
    UTC-normalized chronological ordering, deduplication, episode
    sessionization (`episode_gap_hours`), and strict lookback windowing
    (`extract_leakage_free_window`) preventing future-event leakage.
  - CLI subcommands `link` and `timeline` plus `docs/LINKAGE_AND_TIMELINE.md`.
- **v0.7.0 capabilities**:
  - Decimal-exact UCUM clinical lab unit conversion engine
    (`unicare_align.lab_units`): `LabUnitConverter`, externally injectable
    versioned `LabConversionTable` (`AnalyteConversionRule`, `CustomUnitRule`),
    and cryptographically digested `LabUnitConversionReceipt` /
    `LabUnitBatchResult`.
  - Pure physical UCUM canonicalization and conversion (`unicare_align.ucum`,
    CLI `ucum` subcommand, `docs/UCUM_UNITS.md`).
  - HL7 v2 `OBR` → `DiagnosticReport` and `ORC`+`RXE` → `MedicationRequest`
    mappings in `fhir-r4-v2` (with FHIR R4B conformance models registered).
  - Cross-language Golden Test Corpus (`conformance/golden/vectors_v1.json`)
    and automated verifier (`tests/test_golden_corpus.py`).
- **v0.6.0 capabilities**:
  - Streaming chunked `QualityAccumulator` (`update` / `merge` / `finalize`)
    matching `QualityProfiler.profile` outputs.
  - HL7 v2 `OBX-8` (`Observation.interpretation`), `NTE-3` (`Observation.note`),
    and `DG1` (`Condition`) mappings in `fhir-r4-v2`.
  - Zero-dependency CLI (`python -m unicare_align`: `version`, `schemas`,
    `hl7-to-fhir`, `standardize`, `profile`, `drift baseline`, `drift check`).
- **v0.5.0 capabilities**:
  - Zero-dependency deterministic drift detection (`unicare_align.drift`):
    numeric PSI & quantile drift, categorical JSD drift, null-rate and
    unmapped-code-rate spikes, and serializable `BaselineProfile`.
  - Patient-grouped leakage-free dataset splitting (`patient_grouped_split`)
    and PHI-free `DatasetManifest` (`unicare_align.dataset`).
- **v0.4.0 capabilities**:
  - Deterministic privacy de-identification (`unicare_align.deid`):
    `hmac_pseudonym`, `deterministic_date_shift`, `bucket_age`,
    `mask_identifier`, `hipaa_safe_harbor_policy`, and `pipl_clinical_policy`.
  - `cleaning-v2` and `transform-v2` profiles registered in `compat.py`.
  - `strict_determinism` clock guard in `QualityProfiler`.

## [0.3.0] - 2026-12-01

First public open-source release of `unicare-align` under the Apache License 2.0.

### Added
- Full Apache-2.0 `LICENSE`, `NOTICE`, `CONTRIBUTING.md`, `SECURITY.md`,
  `CODE_OF_CONDUCT.md`, `.gitignore`, `MANIFEST.in`, and PEP 561 `py.typed`.
- Bundled JSON Schema wire contracts under `unicare_align.schemas` with
  zero-dependency `list_schemas()` and `load_schema()` helpers.
- GitHub Actions CI (`.github/workflows/ci.yml`) and tag-driven GitHub Release
  / PyPI Trusted Publisher workflow (`.github/workflows/release.yml`).
- Package-root exports for `__version__`, `canonical_digest`, `FORMAT_PROFILES`,
  `BATCH_RULES_VERSIONS`, `list_schemas`, and `load_schema`.
- Explicit `unicare_align.compat` registry (`RECOMMENDED_PROFILES`,
  `COMPAT_PROFILES`, `ProfileMetadata`, `is_compat_profile`,
  `recommended_profile_for`) separating recommended standard profiles from
  legacy UniCareOS compatibility profiles.
- Runnable end-to-end `examples/quickstart.py` using synthetic healthcare data.

### Fixed
- Untracked previously committed `build/` and `src/unicare_align.egg-info/` artifacts.
- Removed internal UniCareOS migration inventory copies from the open-source repository.

## [0.3.0.dev1] - 2026-11-14

### Added
- `processing-result-0.3.0` and `semantic-handoff-0.3.0` wire contracts separating
  schema/profile identity from runtime configuration (`docs/IDENTITY_CONTRACT.md`).
- Contract-driven `CanonicalTransformer` (`HashKey`, `DirectKey`, field lineage,
  and source record links).
- Seven-dimension `QualityProfiler` and declarative `ConsistencyRule` evaluator.
- `fhir-r4-v2` HL7 v2 → FHIR R4 mapping profile validated against FHIR R4B models.
- `iso8601-v2` format normalization and `units-v2` vital-sign conversion profiles.
- Eight-stage record cleaning (`clean_record`), rule-driven transforms
  (`apply_transform_rules`), and lineage suggestion engine.
- Distribution renamed from `unicare-data-engine` to `unicare-align`.
