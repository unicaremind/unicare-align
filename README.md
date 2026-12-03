# UniCare Align

**Portable, deterministic, zero-dependency data processing engine** for
healthcare data validation, format & unit standardization, HL7 v2 → FHIR R4
mapping, dataset quality profiling, lineage suggestion, and contract-driven
canonical alignment.

Formerly developed inside UniCareOS as `unicare-data-engine`, `unicare-align`
is packaged as a standalone Apache-2.0 library (`pip install unicare-align`,
import package `unicare_align`) with versioned cross-language JSON Schemas in
`schemas/`.

## Why UniCare Align

- **Zero runtime dependencies** — pure Python (`>=3.11`) standard library only;
  easy to embed in services, workers, CLIs, or air-gapped environments.
- **Deterministic & replayable** — no hidden wall-clock reads, network calls,
  or side effects. Every `DataEngine.process` run computes a canonical
  `schema_digest` and `replay_key` over `(input_snapshot, pipeline_version,
  configuration, schema_document, validation_profiles, engine_version,
  contract_version)`.
- **Healthcare-ready building blocks** — HL7 v2 → FHIR R4 (`fhir-r4-v2`,
  conformance-tested against `fhir.resources` R4B), ISO-8601 & vital-sign
  standardization (`iso8601-v2`, `units-v2`), 7-dimension dataset quality
  profiling, and contract-driven canonical table alignment.
- **Clean host boundary** — `unicare-align` owns pure processing and wire
  contracts only. Tenant authorization, Policy decisions, immutable Audit
  persistence, terminology/ontology authority, storage, and workflow
  orchestration stay in the host system (such as UniCareOS).

## Installation

```bash
pip install unicare-align
```

For local development with JSON Schema and FHIR R4B conformance tests:

```bash
pip install -e ".[test,conformance]"
python -m pytest -q
```

## Quickstart

```python
from unicare_align import (
    RECOMMENDED_PROFILES,
    hl7v2_to_fhir,
    parse_hl7v2,
    standardize_batch,
    FieldSpec,
)

# 1. HL7 v2 -> FHIR R4 (using recommended standard profile "fhir-r4-v2")
hl7 = (
    "MSH|^~\\&|HIS|HOSP|ALIGN|HOSP|20261114083000+0800||ADT^A01|MSG-1|P|2.5\r"
    "PID|1||P1001^^^HOSP^MR||Doe^Jane||19880512|F\r"
    "OBX|1|NM|2339-0^Glucose^LN||5.4|mmol/L^mmol/L^UCUM|3.9-6.1||||F|||20261114082500+0800"
)
resources = hl7v2_to_fhir(
    parse_hl7v2(hl7),
    profile=RECOMMENDED_PROFILES["parsing"],
    default_timezone="+08:00",
)

# 2. Batch validation + ISO-8601 & vital-sign standardization
batch = standardize_batch(
    [{"patient_id": "P1001", "date": "2026-11-14T08:30:00+08:00", "temperature": 98.6, "temperature_unit": "F"}],
    profile=(FieldSpec("patient_id", type="string", required=True, pattern=r".+"),),
    format_profile=RECOMMENDED_PROFILES["batch"],
)
```

See [examples/quickstart.py](examples/quickstart.py) for a full runnable example
covering HL7 v2 → FHIR R4, batch standardization, vital-sign conversion,
7-dimension quality profiling, and `DataEngine` replay keys.

## Recommended Profiles vs. Compatibility Profiles

To support both open-source adopters and existing UniCareOS hosts without
breaking historical replay receipts, `unicare-align` separates profiles into
two explicit groups (inspectable via `unicare_align.compat`):

| Domain | Recommended standard profile | Legacy compatibility profile(s) | Notes |
|---|---|---|---|
| Format / Batch | `iso8601-v2` | `portable-v1`, `unicareos-iso8601-v1` | `iso8601-v2` preserves offsets and naive datetimes; legacy profiles append unconditional `Z`. |
| Vital-sign units | `units-v2` | `unicareos-units-v1` | `units-v2` trims unit strings and reports null/non-numeric/nonfinite issues instead of raising. |
| HL7 v2 → FHIR | `fhir-r4-v2` | `unicareos-standardization-v1` | `fhir-r4-v2` honours MSH-2 escapes/repetitions and conforms to FHIR R4B models. |
| Record cleaning | `cleaning-v2` | `unicareos-cleaning-v1` | `cleaning-v2` uses `canonical_digest` deduplication and strict type coercion. |
| Rule transforms | `transform-v2` | `unicareos-transform-v1` | `transform-v2` enforces strict bool/int/float coercion and preserves empty strings. |

**v1.0.0 default profiles:** As of `1.0.0`, all entry points default directly to
the recommended standard profiles (`iso8601-v2`, `units-v2`, `fhir-r4-v2`,
`cleaning-v2`, `transform-v2`). Legacy UniCareOS compatibility profiles remain
explicitly selectable by name for historical replay (see
[docs/V1_MIGRATION.md](docs/V1_MIGRATION.md)).

## Modules & Documentation

| Area | Entry points | Documentation |
|---|---|---|
| Processing & replay identity | `DataEngine`, `Pipeline`, `PipelineStage`, `Snapshot` | [docs/IDENTITY_CONTRACT.md](docs/IDENTITY_CONTRACT.md) |
| Wire contracts & digests | `processing_result_to_dict`, `handoff_to_dict`, `batch_standardization_to_dict`, `canonical_digest`, `canonical_json` | [docs/WIRE_VALIDATION.md](docs/WIRE_VALIDATION.md), `schemas/` |
| Validation | `validate_records`, `FieldSpec` | |
| Format & unit standardization | `standardize_record`, `format_record`, `standardize_batch`, `standardize_vitals`, `standardize_units` | [docs/FORMAT_PROFILES.md](docs/FORMAT_PROFILES.md), [docs/UNIT_CONVERSIONS.md](docs/UNIT_CONVERSIONS.md) |
| Parsing & HL7 v2 → FHIR | `parse_payload`, `parse_hl7v2`, `hl7v2_to_fhir`, `transform_to_target` | [docs/PARSING.md](docs/PARSING.md) |
| Cleaning & record quality | `clean_record`, `evaluate_record_quality`, `apply_field_mappings` | [docs/CLEANING.md](docs/CLEANING.md) |
| Rule-driven transforms | `apply_transform_rules`, `apply_transform_rules_batch`, `TransformRule` | [docs/TRANSFORMS.md](docs/TRANSFORMS.md) |
| Canonical alignment | `CanonicalTransformer`, `HashKey`, `DirectKey` | [docs/CANONICAL.md](docs/CANONICAL.md) |
| Dataset quality & consistency | `QualityProfiler`, `QualityAccumulator`, `ConsistencyRule`, `evaluate_consistency` | [docs/QUALITY.md](docs/QUALITY.md) |
| Privacy de-identification | `deidentify_record`, `deidentify_batch`, `hmac_pseudonym`, `deterministic_date_shift`, `hipaa_safe_harbor_policy`, `pipl_clinical_policy` | [docs/DEIDENTIFICATION.md](docs/DEIDENTIFICATION.md) |
| Drift & AI dataset contracts | `build_baseline_profile`, `detect_drift`, `patient_grouped_split`, `build_dataset_manifest` | [docs/DRIFT_AND_DATASET.md](docs/DRIFT_AND_DATASET.md) |
| UCUM & Decimal lab units | `LabUnitConverter`, `LabConversionTable`, `convert_lab_unit`, `convert_ucum`, `canonicalize_ucum` | [docs/UCUM_UNITS.md](docs/UCUM_UNITS.md) |
| EMPI linkage & clinical timelines | `link_records`, `default_patient_linkage_config`, `build_patient_timelines`, `extract_leakage_free_window` | [docs/LINKAGE_AND_TIMELINE.md](docs/LINKAGE_AND_TIMELINE.md) |
| FHIR Bundle & NDJSON | `build_fhir_bundle`, `validate_fhir_bundle_references`, `iter_fhir_ndjson`, `write_fhir_ndjson` | `unicare_align.fhir_bundle` |
| Clinical text de-id & chunking | `deidentify_text`, `is_valid_cn_id_card`, `chunk_clinical_text` | `unicare_align.text_deid`, `unicare_align.clinical_chunking` |
| Subgroup fairness, CDA & DICOM | `audit_subgroup_fairness`, `parse_cda_xml`, `cda_to_fhir_composition`, `parse_dicom_header`, `deidentify_dicom_header` | `unicare_align.fairness`, `unicare_align.cda`, `unicare_align.dicom_meta` |
| Privacy risk gate & cohorts | `assess_privacy_risk`, `suppress_violating_records`, `build_cohort`, `CohortCriterion`, `compare_site_baselines` | `unicare_align.privacy_risk`, `unicare_align.cohort`, `examples/cookbook_multisite_ai_cohort.py` |
| OMOP CDM v5.4, Bulk ETL, Arrow & benchmarks | `fhir_to_omop`, `stream_fhir_ndjson_to_omop_dir`, `write_omop_parquet`, `profile_arrow`, `detect_drift_arrow`, `deidentify_arrow`, `split_arrow` | `unicare_align.omop`, `unicare_align.omop_bulk`, `unicare_align.arrow_bridge`, [docs/BENCHMARKS.md](docs/BENCHMARKS.md) |
| Unified multimodal de-id | `run_multimodal_deid_pipeline`, `MultimodalDeidPackage` | `unicare_align.multimodal`, CLI `multimodal-deid` |
| Lineage, handoff & shadow | `LineageSuggestionService`, `build_semantic_handoff`, `compare_outputs` | [docs/MIGRATION_FROM_UNICAREOS.md](docs/MIGRATION_FROM_UNICAREOS.md) |
| Profile compatibility & CLI | `RECOMMENDED_PROFILES`, `COMPAT_PROFILES`, `python -m unicare_align` | `unicare_align.compat`, `conformance/golden/` |

## Design & Boundary

```text
snapshot -> Pipeline -> ProcessingResult
                         | quality / lineage / replay_key
                         +-> host adapter -> Policy / Audit / storage
```

Versioned JSON Schemas live in `schemas/` and are independent of Python,
serving as the contract source for HTTP, subprocess, and non-Python consumers.

All fixtures and examples in this repository are synthetic and not for clinical
use. This library is not a medical device and does not replace clinical
judgment.

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for
attribution and third-party standard boundary notes.
