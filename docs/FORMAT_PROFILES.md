# Versioned format profiles

`standardize_record`, `standardize_records` and `standardize_batch` accept the
keyword `format_profile`. Unknown profiles fail before processing, including
empty batches. The package default remains `portable-v1` for existing replay.

| Profile | Purpose | Date parsing and gender behavior | Timezone output |
|---|---|---|---|
| `portable-v1` | Frozen original portable behavior | Historical parser; normalize both gender and sex | Historical unconditional `Z` suffix |
| `unicareos-iso8601-v1` | Record-output compatibility with default UniCareOS FormatMapper | Legacy supported date patterns, stringification of nonempty date values, gender takes precedence over sex | Reproduces the legacy suffix, including malformed offset-plus-Z output |
| `iso8601-v2` | Corrected format behavior, explicit opt-in | Same parsing/precedence as compatibility profile | Preserve explicit nonzero offsets; zero offset becomes one `Z`; naive datetime stays naive |

The compatibility profile is for comparison and replay, not a claim that legacy
output is valid ISO8601. For example `+08:00Z` is reproduced only by the historical
profiles. The corrected profile does not invent a timezone for date-only or
naive values, and does not guess how to repair an already-malformed input. An
unparseable value is preserved. Both selected profiles preserve an unselected
`sex` field when `gender` is present, even if `gender` is empty or unmappable.

Examples:

```python
from unicare_align import standardize_record, standardize_batch
standardize_record({"date": "2026/03/17"}, format_profile="iso8601-v2")
# {"date": "2026-03-17T00:00:00"} -- timezone was not supplied
standardize_record({"date": "2026-03-17T08:30:00+08:00"}, format_profile="iso8601-v2")
# {"date": "2026-03-17T08:30:00+08:00"}
result = standardize_batch(records, format_profile="iso8601-v2")
# result.rules_version == "format-units-0.2.0"
```

Batch receipts bind the choice in `rules_version`:
`portable-v1` → `format-units-0.1.0`;
`unicareos-iso8601-v1` → `format-units-legacy-0.1.0`;
`iso8601-v2` → `format-units-0.2.0`.
These are rule versions, not a new batch wire schema. Units are unchanged;
`format-units-legacy-0.1.0` claims legacy compatibility only for the FORMAT step,
not UnitMapper laboratory conversions, ranges or review routing.

When embedding the function in a DataEngine Pipeline, bind the selected profile
in `Pipeline.version` and configuration (e.g. `formats:iso8601-v2` and
`{"format_profile": "iso8601-v2"}`). Callable closure values are not introspected
by replay identity. Changing the profile requires a new replay namespace; a
host must never reinterpret an old receipt using another profile.

## Record formatting for a host: `format_record`

`format_record(record, *, format_profile, datetime_target)` returns
`FormatResult(record, conversions)`: the formatted copy and how many fields were
normalized per kind (`datetime`, `boolean`, `enum`). It takes the two host
profiles (`RECORD_FORMAT_PROFILES`: `unicareos-iso8601-v1`, `iso8601-v2`) and one
of four `DATETIME_TARGETS`:

| Target | `unicareos-iso8601-v1` | `iso8601-v2` |
|---|---|---|
| `iso8601` | `isoformat() + "Z"` (legacy suffix) | as `standardize_record` above |
| `iso_date` | `YYYY-MM-DD` | same |
| `iso_time` | `HH:MM:SS` | same |
| `unix_timestamp` | seconds; a naive value is read in the process's local timezone | seconds for values with an offset; a naive value is left unchanged and not counted |

The building blocks are public: `parse_datetime`, `render_datetime`,
`normalize_boolean`, `normalize_gender`. Date fields are stringified before
parsing; `gender` takes precedence over `sex`, as in the compatibility profile.

## Acceptance boundary

`tests/test_format_legacy_pin.py` pins `format_record` with
`unicareos-iso8601-v1` to the UniCareOS `FormatMapper.format_record` it replaced:
1,528 records (the 528 of the host's former `verify_data_engine_formats.py` plus
1,000 seeded multi-field records) for all four targets, records and counts,
computed from both on 2026-11-10 with the process timezone set to UTC.

Enum mapping with a caller-supplied table, units, clinical semantics and live
caller activation are not covered. Date parsing uses Python datetime; replay
across Python runtime versions needs its own compatibility verification.
