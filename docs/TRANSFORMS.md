# Rule-driven record transforms

`apply_transform_rules(record, rules)` builds one target record, rule by rule:
read the dotted `source_field`, apply `default_value` or fail a `required` field,
run the named `transform_func`, convert to `field_type`. Batches
(`apply_transform_rules_batch`) report every rejected record by index and error
instead of logging and dropping it.

Field types: `string`, `int64`, `int32`, `float64`, `float32`, `bool`,
`timestamp`. Built-in transforms: `uppercase`, `lowercase`, `trim`, `to_int`,
`to_float`, `to_timestamp`; `transforms=` adds or overrides named functions.
Timestamps accept `%Y-%m-%d %H:%M:%S`, `%Y-%m-%dT%H:%M:%S`, `%Y-%m-%d` and
`%Y/%m/%d %H:%M:%S`; anything else becomes `None`.

## Profile `unicareos-transform-v1` (rules `transform-legacy-0.1.0`)

Reproduces the mapping step of the UniCareOS SDK `TransformOperator.transform`,
including behaviour a later profile should change:

- `bool` uses Python truthiness: `"false"` becomes `True`.
- Text transforms map falsy input (`""`, `0`) to `None`.
- `int32`/`float32` are Python `int`/`float`; width limits apply only when a host
  converts to Arrow.

Intended differences from the legacy operator: an unknown `field_type` fails when
the rule is built (legacy failed at Arrow conversion), and a batch with no
successful record returns an empty result instead of raising.

## Host responsibilities

Arrow/Polars conversion, the logic stamp (wall clock, hospital id) and
patient-id injection stay in the host.

## Acceptance boundary

UniCareOS `scripts/verify_data_engine_transforms.py` compared the legacy
operator's mapped record (Arrow bypassed) with this profile on 3,009 synthetic
cases, exceptions matched by type and message, plus per-record batch outcomes:
zero mismatches (`docs/data-engine/transforms-differential-evidence-20261108.json`).
The legacy operator had no production caller and was deleted on 2026-11-08,
with that script. The outcome digest on the same corpus, identical for both, is
pinned in `tests/test_transforms_legacy_pin.py`: drifting from the
legacy-compatible profile fails that test.
