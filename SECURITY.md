# Security Policy

## Reporting a vulnerability

Do not report security vulnerabilities in public GitHub issues. Please report
them privately via GitHub Security Advisories for this repository (or contact
the maintainers directly) with:

- Affected version and module
- Minimal reproduction steps using **synthetic data only** (never include real PHI/PII)
- Impact assessment (e.g., digest collision, wire-validation bypass, DoS via crafted input)

## Scope and boundaries

`unicare-align` is a deterministic, in-process data processing library with zero
runtime dependencies. Supported security properties include:

- Strict, fail-closed JSON wire validation (rejecting unknown fields, NaN/Inf,
  cyclic containers, and unsupported major contract versions)
- Deterministic SHA-256 content digests (`canonical_digest`, `schema_digest`,
  `replay_key`) without silent fallback or coercion
- Tenant-scoped surrogate key derivation (`HashKey` / `surrogate_key`) without
  silent empty-tenant fallback

Authentication, authorization, Policy decisions, Audit persistence, encryption
at rest/in transit, and clinical safety sign-off are **host responsibilities**
and are outside the scope of this library. This software is not a medical device
and does not replace clinical judgment.
