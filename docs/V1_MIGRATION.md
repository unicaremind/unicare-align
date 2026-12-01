# Migrating from `0.x` to `1.0.0`

`unicare-align` keeps all `0.x` function defaults pinned to legacy
compatibility profiles (`unicareos-*-v1`, `portable-v1`) so existing hosts
(such as UniCareOS) can upgrade safely without silent output or replay-key
drift.

In `1.0.0`, default profiles will switch to the recommended standard profiles
(`V1_DEFAULT_PROFILES`). Legacy compatibility profiles will remain explicitly
selectable by name during the `1.x` series for historical replay.

## 1. Default Profile Changes in `1.0.0`

| Domain | `0.x` default (legacy compat) | `1.0.0` default (`V1_DEFAULT_PROFILES`) |
|---|---|---|
| `format` | `unicareos-iso8601-v1` | `iso8601-v2` |
| `batch` | `portable-v1` | `iso8601-v2` |
| `units` | `unicareos-units-v1` | `units-v2` |
| `parsing` | `unicareos-standardization-v1` | `fhir-r4-v2` |
| `cleaning` | `unicareos-cleaning-v1` | `cleaning-v2` |
| `transforms` | `unicareos-transform-v1` | `transform-v2` |

## 2. Auditing Your Pipelines Before `1.0.0`

Use `audit_v1_readiness` in Python or `python -m unicare_align audit-v1` in CI:

```python
from unicare_align import audit_v1_readiness, warn_if_compat_profile

report = audit_v1_readiness({
    "format": "iso8601-v2",
    "parsing": "unicareos-standardization-v1",
})
assert report["v1_ready"] is False
```

```bash
python -m unicare_align audit-v1 profiles.json --strict
```

## 3. Wire Contract Validation & Cross-Language Parity

Before cutting `1.0.0`, verify all wire outputs with `validate_wire_payload`
(or `python -m unicare_align validate-contract <name> <file>`):

- `processing-result`
- `semantic-handoff`
- `batch-standardization`
- `dataset-manifest`
- `drift-report`
- `lab-unit-receipt`
- `linkage-report`

Any non-Python runtime port must pass all vectors in
`conformance/golden/vectors_v1.json`.
