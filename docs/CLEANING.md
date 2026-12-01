# Record cleaning

`clean_record(data, config)` runs eight stages in order and scores the result;
`evaluate_record_quality(data, config, now_epoch=...)` returns five quality
dimensions plus their mean; `apply_field_mappings(data, mappings)` copies the
source field of every `ACTIVE` mapping to its target.

| Stage | Config key | Effect |
|---|---|---|
| schema_validation | `schema` | warns on empty data and on fields missing from `schema` |
| type_coercion | `schema` (field → `int`/`float`/`bool`/`str`) | converts; a failed conversion warns and keeps the value |
| null_handling | `null_defaults` | fills defaults; other nulls warn |
| deduplication | `dedup_keys` | drops duplicates in a `records` list (by keys, else whole record) |
| normalization | — | strips top-level string values |
| enrichment | `enrichments` | writes `_enriched_<key>`; never overwrites a source value |
| semantic_validation | `semantic_rules` (field → regex) | warns on a failed `re.match` |
| quality_scoring | — | share of non-null scalar fields; the record passes at ≥ 0.5 |

Results carry `rules_version`. Inputs are never mutated. Time is an input:
freshness needs `now_epoch` from the caller, so equal inputs give equal results.

## Profile `unicareos-cleaning-v1` (rules `cleaning-legacy-0.1.0`)

Reproduces the UniCareOS promotion `cleaning_handler` output for output,
including behaviour a later profile should change:

- `bool` coercion is true only for `true`/`1`/`yes` (case-insensitive); anything else is `False`.
- Normalization strips top-level strings only, not nested values or `records`.
- The whole-record dedup signature is the Python repr of the sorted items:
  deterministic for one Python version, not a cross-language contract.
- `schema: None` given explicitly raises `AttributeError`, as legacy did.
- `uniqueness` divides distinct non-null values by all scalar fields, nulls included.

## Host responsibilities

Metrics and latency, tenant binding, zone promotion (RAW → LANDING) and
persistence stay in the host.

## Acceptance boundary

UniCareOS `scripts/verify_data_engine_cleaning.py` runs the actual legacy
handler against this profile on 3,014 synthetic cases (hand-written edges plus a
seeded random corpus), with matching exception types and a pinned clock: zero
mismatches (`docs/data-engine/cleaning-differential-evidence-20261108.json`).
It does not establish clinical equivalence or live caller activation.
