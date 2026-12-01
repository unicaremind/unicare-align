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


def is_compat_profile(profile: str) -> bool:
    """Return True if ``profile`` is a legacy compatibility profile."""
    return profile in COMPAT_PROFILES


def recommended_profile_for(domain: str) -> str:
    """Return the recommended standard profile for ``domain`` (format|batch|units|parsing)."""
    if domain not in RECOMMENDED_PROFILES:
        supported = ", ".join(sorted(RECOMMENDED_PROFILES))
        raise ValueError(f"no recommended profile registered for domain {domain!r} (known: {supported})")
    return RECOMMENDED_PROFILES[domain]


__all__ = [
    "COMPAT_PROFILES",
    "ProfileMetadata",
    "RECOMMENDED_PROFILES",
    "is_compat_profile",
    "recommended_profile_for",
]
