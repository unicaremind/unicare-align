# Migration from UniCareOS

The first extraction is intentionally small. `unicare-align` (formerly `unicare-data-engine`) owns pure
processing and result contracts. UniCareOS remains responsible for tenant
binding, Policy, Audit, PostgreSQL/RLS, Outbox, NATS, Temporal, worker
registration, human review and production readiness.

Do not copy `GovernedPipeline` wholesale: its governance checks, rejected-zone
storage and event publication are host adapter concerns. The adapter should
invoke `DataEngine.process`, then persist and publish the result under the
existing UniCareOS evidence rules.

Next migration slices are validation/profile transforms, quality reports,
lineage facts and the portable semantic handoff builder. `lineage.py` now
contains the pure field-lineage suggestion algorithm; its output is only a
candidate and must be reviewed/persisted by the host. `handoff.py` now emits a
reference-only portable handoff from completed or partial processing results;
the UniCareOS adapter must add Policy, Audit and durable delivery evidence.
`shadow.py` provides a no-side-effect legacy/candidate output comparison for
migration windows; it never selects the candidate result or changes production
traffic.
Ontology and terminology remain external provider ports.

`standardization.py` contains the first migrated pure rules from the legacy
`FormatMapper` (date, boolean and gender). Terminology lookup, unit tables,
review routing and persistence remain host responsibilities.

`units.py` now contains pure temperature, weight and height conversions. Lab
analyte tables, physiologic range gates and quality flags remain in UniCareOS;
they depend on governed configuration and clinical review semantics.

`validation.py` provides the first portable profile validator for required
fields, primitive types, enum, numeric bounds and regex patterns. It retains
the original rejected record with deterministic error codes; the host decides
whether to persist, review, retry or block the batch.

`standardize_batch` combines that optional profile validation with the migrated
format and basic-unit rules and returns input/output digests plus rejected
records. It has no review queue, terminology lookup or persistence side effect.
Its `batch-standardization-0.1.0` JSON contract is defined in `schemas/` and
validated by the wire helpers; hosts must call these helpers before persistence
or review routing. JSON Schema tests check structural constraints; digest
recomputation and rejection-index integrity are additional Python checks.
The input digest is shape-checked only: original accepted inputs cannot be
reconstructed from transformed records.

JSON schemas in `schemas/` define the cross-language `processing-result-0.2.0`
and `semantic-handoff-0.2.0` wire shapes. Consumers must reject unsupported
major versions before persistence or projection.

## Evidence limits and open migration work

Current tests are synthetic. Real caller replacement, full semantic equivalence,
production wiring and open-source release acceptance remain unverified.
`processing-result-0.3.0` now binds schema/profile identity separately from
configuration and versions replay identity; see `IDENTITY_CONTRACT.md`.
Policy, Audit, tenancy, durable storage, messaging and
terminology/ontology authority remain host or external-service responsibilities.
