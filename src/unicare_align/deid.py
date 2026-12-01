"""Deterministic, zero-dependency privacy de-identification for healthcare records.

This module implements pure, replayable de-identification primitives suitable for
preparing clinical datasets for AI training, retrieval, analytics, and audit-safe
handoffs:

* ``hmac_pseudonym`` — keyed HMAC-SHA256 tenant-scoped pseudonymization
* ``deterministic_date_shift`` — subject-consistent date/datetime shifting that
  preserves relative clinical intervals (e.g. admission -> lab -> discharge)
* ``bucket_age`` — age capping/bucketing (e.g. HIPAA Safe Harbor >89 -> "90+")
* ``mask_identifier`` — deterministic partial masking for IDs/phones
* ``deidentify_record`` / ``deidentify_batch`` — policy-driven record and batch
  de-identification with SHA-256 input/output digests and action receipts

Key management, policy approval, consent verification, and re-identification
escrow remain host responsibilities; secrets are never stored in receipts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import hmac
from typing import Any, Mapping, Sequence

from .models import canonical_digest

DEID_RULES_VERSION = "deid-0.1.0"
DEID_ACTIONS = ("drop", "redact", "mask", "hmac", "date_shift", "age_bucket")


def _require_secret(secret: bytes | str) -> bytes:
    if isinstance(secret, str):
        raw = secret.encode("utf-8")
    elif isinstance(secret, (bytes, bytearray)):
        raw = bytes(secret)
    else:
        raise TypeError("secret must be bytes or str")
    if len(raw) < 16:
        raise ValueError("secret must be at least 16 bytes")
    return raw


def _require_tenant(tenant_id: str) -> str:
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id is required")
    return tenant_id.strip()


def hmac_pseudonym(
    value: Any,
    *,
    secret: bytes | str,
    tenant_id: str,
    namespace: str = "",
    length: int = 32,
) -> str:
    """Deterministic keyed HMAC-SHA256 pseudonym scoped by tenant and namespace."""
    key = _require_secret(secret)
    tenant = _require_tenant(tenant_id)
    if not isinstance(length, int) or not 16 <= length <= 64:
        raise ValueError("length must be an integer between 16 and 64")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("value must be non-empty for pseudonymization")
    msg = f"{tenant}|{namespace}|{value}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:length]


def compute_date_shift_days(
    subject_key: str,
    *,
    secret: bytes | str,
    tenant_id: str,
    max_shift_days: int = 365,
) -> int:
    """Return a stable non-zero integer day offset in ``[-max_shift_days, +max_shift_days]``."""
    key = _require_secret(secret)
    tenant = _require_tenant(tenant_id)
    if not isinstance(subject_key, str) or not subject_key.strip():
        raise ValueError("subject_key is required for date_shift")
    if not isinstance(max_shift_days, int) or max_shift_days < 1:
        raise ValueError("max_shift_days must be a positive integer")
    digest = hmac.new(key, f"{tenant}|date_shift|{subject_key.strip()}".encode("utf-8"), hashlib.sha256).digest()
    raw = int.from_bytes(digest[:8], "big")
    # Map uniformly onto {-max_shift_days..-1, +1..+max_shift_days} so offset is never 0.
    span = 2 * max_shift_days
    slot = raw % span
    return slot - max_shift_days if slot < max_shift_days else (slot - max_shift_days + 1)


def deterministic_date_shift(
    value: Any,
    *,
    subject_key: str,
    secret: bytes | str,
    tenant_id: str,
    max_shift_days: int = 365,
) -> Any:
    """Shift an ISO-8601 date or datetime by a subject-consistent non-zero day offset.

    Preserves date-only vs datetime form and any explicit timezone suffix (``Z`` or
    ``±HH:MM``). Returns ``None`` for ``None``; raises ``ValueError`` for unparseable
    non-empty strings so callers fail closed rather than silently leaking raw dates.
    """
    if value is None:
        return None
    days = compute_date_shift_days(
        subject_key, secret=secret, tenant_id=tenant_id, max_shift_days=max_shift_days
    )
    delta = timedelta(days=days)
    if isinstance(value, datetime):
        return value + delta
    if isinstance(value, date):
        return value + delta
    if not isinstance(value, str):
        raise ValueError(f"unsupported date value type: {type(value).__name__}")
    text = value.strip()
    if not text:
        return value
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return (date.fromisoformat(text) + delta).isoformat()
    has_z = text.endswith("Z")
    parsed = datetime.fromisoformat(text[:-1] + "+00:00" if has_z else text)
    shifted = (parsed + delta).isoformat()
    return shifted[:-6] + "Z" if has_z and shifted.endswith("+00:00") else shifted


def bucket_age(value: Any, *, cap: int = 89, bucket_label: str = "90+") -> Any:
    """Cap ages above ``cap`` into ``bucket_label`` (default HIPAA Safe Harbor >89 -> '90+')."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("age must be numeric, not bool")
    numeric = float(value)
    if numeric < 0:
        raise ValueError("age must be non-negative")
    if numeric > cap:
        return bucket_label
    return int(numeric) if numeric.is_integer() else numeric


def mask_identifier(
    value: Any,
    *,
    keep_prefix: int = 0,
    keep_suffix: int = 4,
    mask_char: str = "*",
) -> Any:
    """Deterministically mask an identifier string while optionally retaining prefix/suffix."""
    if value is None:
        return None
    if keep_prefix < 0 or keep_suffix < 0:
        raise ValueError("keep_prefix and keep_suffix must be non-negative")
    if not isinstance(mask_char, str) or len(mask_char) != 1:
        raise ValueError("mask_char must be a single character")
    text = str(value)
    if not text:
        return text
    if keep_prefix + keep_suffix >= len(text):
        return mask_char * len(text)
    masked_len = len(text) - keep_prefix - keep_suffix
    prefix = text[:keep_prefix] if keep_prefix else ""
    suffix = text[-keep_suffix:] if keep_suffix else ""
    return f"{prefix}{mask_char * masked_len}{suffix}"


@dataclass(frozen=True)
class DeidFieldRule:
    """Declarative de-identification rule for a single top-level record field."""

    field: str
    action: str
    namespace: str = ""
    replacement: str = "[REDACTED]"
    keep_prefix: int = 0
    keep_suffix: int = 4
    age_cap: int = 89
    age_bucket_label: str = "90+"
    max_shift_days: int = 365
    pseudonym_length: int = 32

    def __post_init__(self) -> None:
        if not self.field.strip():
            raise ValueError("field name is required")
        if self.action not in DEID_ACTIONS:
            raise ValueError(f"unsupported deid action: {self.action!r}")


@dataclass(frozen=True)
class DeidPolicy:
    """Versioned collection of field rules plus optional subject-key field for date shifting."""

    name: str
    version: str
    rules: tuple[DeidFieldRule, ...]
    subject_id_field: str | None = "patient_id"

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.version.strip():
            raise ValueError("policy name and version are required")


@dataclass(frozen=True)
class DeidResult:
    """De-identified record plus secret-free audit/replay receipt."""

    record: dict[str, Any]
    actions_applied: tuple[tuple[str, str], ...]
    policy_name: str
    policy_version: str
    input_digest: str
    output_digest: str
    rules_version: str = DEID_RULES_VERSION


@dataclass(frozen=True)
class BatchDeidResult:
    """Batch de-identification output with deterministic input/output digests."""

    records: tuple[dict[str, Any], ...]
    actions_counts: Mapping[str, int]
    policy_name: str
    policy_version: str
    input_digest: str
    output_digest: str
    rules_version: str = DEID_RULES_VERSION


def deidentify_record(
    record: Mapping[str, Any],
    policy: DeidPolicy,
    *,
    secret: bytes | str,
    tenant_id: str,
    subject_id: str | None = None,
) -> DeidResult:
    """Apply ``policy`` deterministically to ``record`` without mutating the input."""
    _require_secret(secret)
    tenant = _require_tenant(tenant_id)
    input_digest = canonical_digest(dict(record))
    out = dict(record)
    resolved_subject = subject_id
    if resolved_subject is None and policy.subject_id_field:
        raw_subj = record.get(policy.subject_id_field)
        if raw_subj is not None and str(raw_subj).strip():
            resolved_subject = str(raw_subj).strip()

    applied: list[tuple[str, str]] = []
    for rule in policy.rules:
        if rule.field not in out:
            continue
        value = out[rule.field]
        if rule.action == "drop":
            del out[rule.field]
            applied.append((rule.field, "drop"))
            continue
        if value is None:
            continue
        if rule.action == "redact":
            out[rule.field] = rule.replacement
        elif rule.action == "mask":
            out[rule.field] = mask_identifier(
                value, keep_prefix=rule.keep_prefix, keep_suffix=rule.keep_suffix
            )
        elif rule.action == "hmac":
            out[rule.field] = hmac_pseudonym(
                value,
                secret=secret,
                tenant_id=tenant,
                namespace=rule.namespace or rule.field,
                length=rule.pseudonym_length,
            )
        elif rule.action == "date_shift":
            if not resolved_subject:
                raise ValueError(
                    f"date_shift on field {rule.field!r} requires subject_id or policy.subject_id_field"
                )
            out[rule.field] = deterministic_date_shift(
                value,
                subject_key=resolved_subject,
                secret=secret,
                tenant_id=tenant,
                max_shift_days=rule.max_shift_days,
            )
        elif rule.action == "age_bucket":
            out[rule.field] = bucket_age(
                value, cap=rule.age_cap, bucket_label=rule.age_bucket_label
            )
        applied.append((rule.field, rule.action))

    return DeidResult(
        record=out,
        actions_applied=tuple(applied),
        policy_name=policy.name,
        policy_version=policy.version,
        input_digest=input_digest,
        output_digest=canonical_digest(out),
    )


def deidentify_batch(
    records: Sequence[Mapping[str, Any]],
    policy: DeidPolicy,
    *,
    secret: bytes | str,
    tenant_id: str,
) -> BatchDeidResult:
    """De-identify a sequence of records and return aggregate action counts and digests."""
    _require_secret(secret)
    tenant = _require_tenant(tenant_id)
    input_digest = canonical_digest([dict(r) for r in records])
    output: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for row in records:
        res = deidentify_record(row, policy, secret=secret, tenant_id=tenant)
        output.append(res.record)
        for _, action in res.actions_applied:
            counts[action] = counts.get(action, 0) + 1
    return BatchDeidResult(
        records=tuple(output),
        actions_counts=counts,
        policy_name=policy.name,
        policy_version=policy.version,
        input_digest=input_digest,
        output_digest=canonical_digest(output),
    )


def hipaa_safe_harbor_policy() -> DeidPolicy:
    """Reference HIPAA Safe Harbor de-identification policy for common clinical fields."""
    return DeidPolicy(
        name="hipaa-safe-harbor",
        version="1.0.0",
        subject_id_field="patient_id",
        rules=(
            DeidFieldRule("patient_id", "hmac", namespace="patient"),
            DeidFieldRule("mrn", "hmac", namespace="mrn"),
            DeidFieldRule("patient_name", "drop"),
            DeidFieldRule("name", "drop"),
            DeidFieldRule("ssn", "drop"),
            DeidFieldRule("phone", "drop"),
            DeidFieldRule("email", "drop"),
            DeidFieldRule("address", "drop"),
            DeidFieldRule("birth_date", "date_shift"),
            DeidFieldRule("admission_date", "date_shift"),
            DeidFieldRule("discharge_date", "date_shift"),
            DeidFieldRule("visit_date", "date_shift"),
            DeidFieldRule("age", "age_bucket", age_cap=89, age_bucket_label="90+"),
        ),
    )


def pipl_clinical_policy() -> DeidPolicy:
    """Reference PIPL clinical de-identification policy for common Chinese HIS/EMR fields."""
    return DeidPolicy(
        name="pipl-clinical",
        version="1.0.0",
        subject_id_field="patient_id",
        rules=(
            DeidFieldRule("patient_id", "hmac", namespace="patient"),
            DeidFieldRule("id_card", "drop"),
            DeidFieldRule("id_number", "drop"),
            DeidFieldRule("patient_name", "drop"),
            DeidFieldRule("name", "drop"),
            DeidFieldRule("phone", "mask", keep_prefix=3, keep_suffix=4),
            DeidFieldRule("mobile", "mask", keep_prefix=3, keep_suffix=4),
            DeidFieldRule("address", "redact"),
            DeidFieldRule("birth_date", "date_shift"),
            DeidFieldRule("admission_date", "date_shift"),
            DeidFieldRule("discharge_date", "date_shift"),
            DeidFieldRule("age", "age_bucket", age_cap=89, age_bucket_label="90+"),
        ),
    )


__all__ = [
    "BatchDeidResult",
    "DEID_ACTIONS",
    "DEID_RULES_VERSION",
    "DeidFieldRule",
    "DeidPolicy",
    "DeidResult",
    "bucket_age",
    "compute_date_shift_days",
    "deidentify_batch",
    "deidentify_record",
    "deterministic_date_shift",
    "hipaa_safe_harbor_policy",
    "hmac_pseudonym",
    "mask_identifier",
    "pipl_clinical_policy",
]
