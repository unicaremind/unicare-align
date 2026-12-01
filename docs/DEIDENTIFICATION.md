# Deterministic De-identification (`unicare_align.deid`)

`unicare_align.deid` provides pure, deterministic, zero-dependency privacy
de-identification primitives for preparing healthcare records before AI
training, retrieval, analytics, or cross-boundary handoffs.

## Primitives

| Function | Behaviour |
|---|---|
| `hmac_pseudonym(value, *, secret, tenant_id, namespace="", length=32)` | Keyed HMAC-SHA256 pseudonym scoped by tenant and namespace. Fails closed if `secret` < 16 bytes or `tenant_id` is blank. |
| `deterministic_date_shift(value, *, subject_key, secret, tenant_id, max_shift_days=365)` | Shifts ISO-8601 `YYYY-MM-DD` dates and datetimes by a subject-consistent non-zero day offset, preserving relative clinical intervals for the same patient. |
| `bucket_age(value, *, cap=89, bucket_label="90+")` | Caps ages above `cap` into `bucket_label` (HIPAA Safe Harbor default `>89 -> "90+"`). |
| `mask_identifier(value, *, keep_prefix=0, keep_suffix=4, mask_char="*")` | Deterministically masks identifiers (e.g. phones, account numbers). |
| `deidentify_record(record, policy, *, secret, tenant_id, subject_id=None)` | Applies a `DeidPolicy` without mutating the input and returns a secret-free `DeidResult` with `input_digest`, `output_digest`, and `actions_applied`. |
| `deidentify_batch(records, policy, *, secret, tenant_id)` | Batch wrapper returning `BatchDeidResult` with aggregate action counts and digests. |

## Reference policies

- `hipaa_safe_harbor_policy()` — HMAC pseudonymization for `patient_id`/`mrn`,
  drops direct identifiers (`name`, `ssn`, `phone`, `email`, `address`),
  date-shifts clinical dates, and caps age `>89` to `"90+"`.
- `pipl_clinical_policy()` — HMAC pseudonymization for `patient_id`, drops
  `id_card`/`id_number`/`name`, masks `phone`/`mobile` (`3+4`), redacts
  `address`, date-shifts clinical dates, and caps age `>89`.

## Host boundary

`unicare-align` never manages keys, consent, break-glass approval, or
re-identification escrow. Hosts must inject tenant-scoped secrets from an
approved secret manager and persist `DeidResult` receipts under their own
Policy and Audit governance.
