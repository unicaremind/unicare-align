# Contract-driven canonical alignment

`unicare_align.canonical.CanonicalTransformer` turns one source row into canonical
rows according to a mapping contract the caller supplies. It is pure: no files,
database, network or clock.

```python
from unicare_align import CanonicalTransformer, HashKey

t = CanonicalTransformer(
    mapping=mapping, registry=registry, canonical_schema=schema,
    code_map={("ICD-10", "A01"): "A01.000"},
    primary_keys={("charge", None): HashKey(("rid", "charge_no"))},
    source_system="hospital_his",
)
out = t.transform_row(tenant_id="T-1", source_table="visit", row=row)
out.rows   # CanonicalRow(entity, canonical_id, fields, field_confidence, field_lineage)
out.links  # SourceRecordLink per row: source table, source key, row hash, versions
```

## Inputs

| Argument | Shape | Notes |
|---|---|---|
| `mapping` | `{"version", "mappings": [rule], "table_qualifiers": {table_label: {key: value}}}` | a rule is `{"rule_id", "source": {"table", "field"}, "target": {"entity", "field"}, "transform", "sensitivity", "confidence", "decision_status"}`; only `ACTIVE` rules (no status counts as active) are compiled, the rest are listed in `skipped_rules` |
| `registry` | `{"registry_version", "tables": [{"table_label", "table", "business_key", "primary_key"}]}` | rows may name a table by label or by English name |
| `canonical_schema` | `{"entities": [{"entity", "primary_id"}]}` | `schema_extension` may add entities, never redefine one |
| `primary_keys` | `{(entity, table_label or None): HashKey(fields) or DirectKey(field)}` | how to derive the entity id when no rule hashes it |
| `qualifier_columns` | `{qualifier: column}` | column names for table qualifiers (default: the qualifier name) |
| `verbs` | `{name: fn(value) -> value}` | domain transforms beyond the built-ins |
| `code_map`, `codebooks` | `{(system, code): target}`, `{table_label: {book: {code: value}}}` | code normalization |
| `validate_tenant` | `fn(tenant) -> str` | the default strips and rejects an empty tenant |

## Transforms

| Transform | Result | Confidence |
|---|---|---|
| `direct` (or none) | the value | the rule's |
| `hash:<label>` | tenant-scoped surrogate key (first 32 hex of SHA-256 over `tenant|value`) | the rule's |
| `hashkey:<a+b+…>` | surrogate key over several row fields, in order | the rule's |
| `code_normalize:<system>` | `code_map` hit | the rule's; a miss keeps the raw value with `check` |
| `codebook:<name>` | the table's codebook hit | a miss keeps the raw value with `check` |
| `date`, `datetime` | `date`, `datetime` (`/` separators accepted; an unparseable datetime falls back to its date) | the rule's; malformed values raise |
| `decimal`, `int` | `Decimal`, `int` (integral decimals such as `"8.00"` accepted, others raise) | the rule's |
| `flag_to_bool` | `value == "1"` | the rule's |
| `json_collect` (`a|b|c` source) | dict of the non-blank columns, numbers as `Decimal` | the rule's |
| `normalize_sex` | GB/T 2261.1: `1` male, `2` female, `0`/`9` unknown | the rule's |

A missing value gives `None` with confidence `missing`. An unknown transform raises
`ValueError`. Lineage refs record rule, transform, registry and mapping versions and
`source_system`; ids derived from `primary_keys` get their own refs.

## Provenance

Extracted from UniCareOS, which keeps its contracts (`shared/contracts/registries/…`),
key specs, qualifier columns and domain verbs and passes them in.
`tests/test_canonical_legacy_pin.py` pins this engine to the UniCareOS transformer on
a synthetic contract covering every built-in transform, key spec, qualifier, codebook
and schema extension.
