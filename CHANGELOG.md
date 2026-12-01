# Changelog

All notable changes to `unicare-align` are documented in this file.
This project follows [Semantic Versioning](https://semver.org/) and versions
wire contracts independently under `schemas/`.

## [Unreleased]

### Added
- Full Apache-2.0 `LICENSE`, `NOTICE`, `CONTRIBUTING.md`, `SECURITY.md`,
  `CODE_OF_CONDUCT.md`, `.gitignore`, `MANIFEST.in`, and PEP 561 `py.typed`.
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) covering Python
  3.11–3.13, FHIR R4B conformance tests, wheel build, and zero-dependency install check.
- Package-root exports for `__version__`, `canonical_digest`, `FORMAT_PROFILES`,
  and `BATCH_RULES_VERSIONS`.
- Explicit `unicare_align.compat` registry (`RECOMMENDED_PROFILES`,
  `COMPAT_PROFILES`, `is_compat_profile`, `recommended_profile_for`) separating
  recommended standard profiles from legacy UniCareOS compatibility profiles.
- Runnable end-to-end `examples/quickstart.py` using synthetic healthcare data.

### Fixed
- Untracked previously committed `build/` and `src/unicare_align.egg-info/` artifacts.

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
