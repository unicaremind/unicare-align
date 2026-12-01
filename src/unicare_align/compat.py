"""Explicit compatibility-profile registry and standard-profile recommendations.

``unicare-align`` keeps two families of profiles:

* **Recommended standard profiles** (``RECOMMENDED_PROFILES``) — spec-compliant
  behaviour intended for open-source users and new pipelines
  (``iso8601-v2``, ``units-v2``, ``fhir-r4-v2``).
* **Legacy compatibility profiles** (``COMPAT_PROFILES``) — byte-for-byte
  reproductions of historical UniCareOS behaviour (``unicareos-*-v1`` and
  ``portable-v1``), retained so existing hosts can shadow-compare, replay
  historical receipts, and migrate without silent drift.

Existing 0.3.x function defaults remain unchanged to preserve replay
compatibility; switching defaults to the recommended standard profiles is
scheduled for the 1.0.0 breaking release.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ProfileMetadata:
    """Lifecycle and governance metadata for a named processing profile."""

    name: str
    domain: str
    rules_version: str
    kind: str  # "recommended" | "compat"
    replacement: str | None = None
    notes: str = ""


RECOMMENDED_PROFILES: Mapping[str, str] = {
    "format": "iso8601-v2",
    "batch": "iso8601-v2",
    "units": "units-v2",
    "parsing": "fhir-r4-v2",
    "cleaning": "cleaning-v2",
    "transforms": "transform-v2",
}

COMPAT_PROFILES: Mapping[str, ProfileMetadata] = {
    "portable-v1": ProfileMetadata(
        name="portable-v1",
        domain="batch",
        rules_version="format-units-0.1.0",
        kind="compat",
        replacement="iso8601-v2",
        notes="Frozen initial portable batch format profile; appends unconditional 'Z' suffix.",
    ),
    "unicareos-iso8601-v1": ProfileMetadata(
        name="unicareos-iso8601-v1",
        domain="format",
        rules_version="format-units-legacy-0.1.0",
        kind="compat",
        replacement="iso8601-v2",
        notes="Reproduces legacy UniCareOS FormatMapper output for differential cutover and replay.",
    ),
    "unicareos-units-v1": ProfileMetadata(
        name="unicareos-units-v1",
        domain="units",
        rules_version="units-legacy-0.1.0",
        kind="compat",
        replacement="units-v2",
        notes="Reproduces legacy UniCareOS UnitMapper vitals path (raises on non-numeric values).",
    ),
    "unicareos-standardization-v1": ProfileMetadata(
        name="unicareos-standardization-v1",
        domain="parsing",
        rules_version="standardization-legacy-0.1.0",
        kind="compat",
        replacement="fhir-r4-v2",
        notes="Reproduces legacy UniCareOS HL7 v2 -> FHIR helper output (non-R4 datatypes/keys).",
    ),
    "unicareos-cleaning-v1": ProfileMetadata(
        name="unicareos-cleaning-v1",
        domain="cleaning",
        rules_version="cleaning-legacy-0.1.0",
        kind="compat",
        replacement="cleaning-v2",
        notes="Reproduces legacy UniCareOS eight-stage cleaning pipeline (Python repr dedup).",
    ),
    "unicareos-transform-v1": ProfileMetadata(
        name="unicareos-transform-v1",
        domain="transforms",
        rules_version="transform-legacy-0.1.0",
        kind="compat",
        replacement="transform-v2",
        notes="Reproduces legacy UniCareOS TransformOperator (Python truthy bool coercion).",
    ),
}


@dataclass(frozen=True)
class DeprecationNotice:
    """Structured v1.0.0 migration notice for a legacy compatibility profile."""

    profile: str
    domain: str
    replacement: str
    removal_or_default_change_version: str = "1.0.0"
    notes: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "profile": self.profile,
            "domain": self.domain,
            "replacement": self.replacement,
            "target_version": self.removal_or_default_change_version,
            "notes": self.notes,
        }


V1_DEFAULT_PROFILES: Mapping[str, str] = dict(RECOMMENDED_PROFILES)


def is_compat_profile(profile: str) -> bool:
    """Return True if ``profile`` is a legacy compatibility profile."""
    return profile in COMPAT_PROFILES


def recommended_profile_for(domain: str) -> str:
    """Return the recommended standard profile for ``domain``."""
    if domain not in RECOMMENDED_PROFILES:
        supported = ", ".join(sorted(RECOMMENDED_PROFILES))
        raise ValueError(f"no recommended profile registered for domain {domain!r} (known: {supported})")
    return RECOMMENDED_PROFILES[domain]


def check_profile_deprecation(profile: str) -> DeprecationNotice | None:
    """Return a ``DeprecationNotice`` if ``profile`` is a legacy compat profile."""
    meta = COMPAT_PROFILES.get(profile)
    if meta is None:
        return None
    return DeprecationNotice(
        profile=meta.name,
        domain=meta.domain,
        replacement=meta.replacement or recommended_profile_for(meta.domain),
        notes=meta.notes,
    )


def warn_if_compat_profile(profile: str, *, stacklevel: int = 2) -> DeprecationNotice | None:
    """Emit a ``DeprecationWarning`` if ``profile`` is a legacy compat profile."""
    import warnings

    notice = check_profile_deprecation(profile)
    if notice is not None:
        warnings.warn(
            f"Profile {notice.profile!r} (domain={notice.domain}) is a legacy compatibility "
            f"profile; v1.0.0 will switch defaults to {notice.replacement!r}.",
            DeprecationWarning,
            stacklevel=stacklevel,
        )
    return notice


def audit_v1_readiness(configured_profiles: Mapping[str, str]) -> dict[str, object]:
    """Audit a caller's ``{domain: profile}`` map for v1.0.0 default-switch readiness."""
    deprecations: list[dict[str, str]] = []
    unknown_domains: list[str] = []
    for domain, profile in sorted(configured_profiles.items()):
        if domain not in RECOMMENDED_PROFILES:
            unknown_domains.append(domain)
        notice = check_profile_deprecation(profile)
        if notice is not None:
            deprecations.append(notice.to_dict())
    return {
        "v1_ready": len(deprecations) == 0 and len(unknown_domains) == 0,
        "deprecations": deprecations,
        "unknown_domains": unknown_domains,
        "v1_defaults": dict(V1_DEFAULT_PROFILES),
    }


__all__ = [
    "COMPAT_PROFILES",
    "DeprecationNotice",
    "ProfileMetadata",
    "RECOMMENDED_PROFILES",
    "V1_DEFAULT_PROFILES",
    "audit_v1_readiness",
    "check_profile_deprecation",
    "is_compat_profile",
    "recommended_profile_for",
    "warn_if_compat_profile",
]
