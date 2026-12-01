# Dataset quality profiling

`QualityProfiler().profile(rows, spec, now=...)` and `await profile_async(...)`
measure a dataset (rows as mappings) against a `DatasetQualitySpec` and return a
`ProfileResult`: `row_count`, `overall_score`, `dimensions` (one score per measured
dimension) and `breakdown` (`DimensionScore` with evaluated/passed counts and
per-column or per-rule details).

| Dimension | Governed by | Score |
|---|---|---|
| completeness | `ColumnQualitySpec.required` | non-null cells / cells over required columns (blank strings are null) |
| uniqueness | `unique` | distinct / non-null values over unique columns (values must be hashable) |
| range | `min_value`, `max_value` | in-bounds / numeric values (non-numeric values are skipped) |
| pattern | `pattern` | regex fullmatch / non-null values |
| freshness | `freshness_column`, `freshness_threshold_seconds` | newest timestamp: 1.0 within the threshold, linear to 0.0 at twice it; no parseable timestamp: 0.0 |
| consistency | `consistency_rules` | rows meeting `then` / rows meeting `if`, over all rules |
| accuracy | `accuracy_ref_field`, `entity_type` (async only) | rows equal to their golden record / rows that have one |

A dimension with no governing expectation is skipped, not scored 0. `overall_score`
is the mean of the measured dimensions, weighted by `spec.weights` (default 1.0), and
**0.0 when nothing was measured**, so an unmeasured dataset cannot pass a gate.
Naive timestamps are read as UTC. Results are deterministic for the same rows, spec
and `now`.

## Consistency rules

`unicare_align.consistency`: a rule is `if <predicate> then <predicate>`, given as a
dict or a `ConsistencyRule`:

```python
{"if": {"field": "status", "op": "eq", "value": "discharged"},
 "then": {"field": "discharge_date", "op": "not_null"},
 "description": "a discharge needs a date"}
```

Operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte` (numeric when both sides coerce to a
number, else text), `in`, `not_in` (list membership), `not_null`, `is_null`,
`matches` (regex fullmatch). An unknown operator raises `ValueError`.
`evaluate_consistency(rows, rules)` returns the score, counts and per-rule results.

## Accuracy

Accuracy needs the golden records the host masters. Pass an object with
`async resolve(tenant_id, entity_type, row) -> mapping | None` (the
`AccuracyReferenceProvider` protocol) and a `tenant_id`; a row with no golden record
is excluded. Values match when both are null, or their trimmed, lowercased text is
equal.

## Hosts and compatibility

Specs and rules are read by attribute, so a host can keep its own spec types. These
are the semantics of the UniCareOS SDK `QualityProfiler` and `consistency_rules`,
which delegate here since 2026-11-10; `tests/test_quality_legacy_pin.py` pins them
(1,500 seeded datasets, sync and async). They replace this package's earlier
simplified profiler, whose per-column scores and overall 1.0 for an unmeasured
dataset are gone.
