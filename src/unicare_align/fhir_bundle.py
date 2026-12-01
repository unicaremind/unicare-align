"""Zero-dependency FHIR R4 Bundle assembly, reference integrity checks, and NDJSON I/O."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .models import canonical_digest

FHIR_BUNDLE_RULES_VERSION = "fhir-bundle-0.1.0"
SUPPORTED_BUNDLE_TYPES = ("collection", "transaction", "batch", "document", "searchset")


def _deterministic_uuid(seed: str) -> str:
    """RFC-4122-shaped deterministic UUID derived from SHA-256 (zero randomness)."""
    h = sha256(seed.encode("utf-8")).hexdigest()
    # Set version 5 nibble and variant bits for valid UUID formatting
    v = f"{h[0:8]}-{h[8:12]}-5{h[13:16]}-{hex((int(h[16], 16) & 0x3) | 0x8)[2:]}{h[17:20]}-{h[20:32]}"
    return v


def build_fhir_bundle(
    resources: Sequence[Mapping[str, Any]],
    *,
    bundle_type: str = "collection",
    bundle_id: str | None = None,
    full_url_prefix: str = "urn:uuid:",
) -> dict[str, Any]:
    """Wrap FHIR R4 resources into a deterministic FHIR R4 ``Bundle``."""
    if bundle_type not in SUPPORTED_BUNDLE_TYPES:
        raise ValueError(
            f"unsupported bundle_type {bundle_type!r} (expected one of {', '.join(SUPPORTED_BUNDLE_TYPES)})"
        )
    normalized = [dict(r) for r in resources]
    entries: list[dict[str, Any]] = []
    for idx, res in enumerate(normalized, start=1):
        rtype = str(res.get("resourceType") or "").strip()
        rid = str(res.get("id") or "").strip()
        if not rtype:
            raise ValueError(f"resource at index {idx - 1} is missing resourceType")
        if full_url_prefix == "urn:uuid:":
            full_url = f"urn:uuid:{_deterministic_uuid(f'{rtype}/{rid or idx}')}"
        else:
            prefix = full_url_prefix.rstrip("/")
            full_url = f"{prefix}/{rtype}/{rid or idx}"
        entry: dict[str, Any] = {
            "fullUrl": full_url,
            "resource": res,
        }
        if bundle_type in ("transaction", "batch"):
            entry["request"] = {
                "method": "PUT" if rid else "POST",
                "url": f"{rtype}/{rid}" if rid else rtype,
            }
        entries.append(entry)

    resolved_id = (
        bundle_id.strip()
        if isinstance(bundle_id, str) and bundle_id.strip()
        else f"bundle-{canonical_digest({'type': bundle_type, 'entries': entries})[:16]}"
    )
    bundle: dict[str, Any] = {
        "resourceType": "Bundle",
        "id": resolved_id,
        "type": bundle_type,
        "entry": entries,
    }
    if bundle_type == "searchset":
        bundle["total"] = len(entries)
    return bundle


@dataclass(frozen=True)
class BundleValidationReport:
    """Referential integrity and duplicate-ID audit for a FHIR Bundle or resource list."""

    valid: bool
    resource_count: int
    dangling_references: tuple[dict[str, str], ...]
    duplicate_ids: tuple[str, ...]
    bundle_digest: str
    rules_version: str = FHIR_BUNDLE_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "resource_count": self.resource_count,
            "dangling_references": [dict(d) for d in self.dangling_references],
            "duplicate_ids": list(self.duplicate_ids),
            "bundle_digest": self.bundle_digest,
            "rules_version": self.rules_version,
        }


def _extract_references(node: Any, path: str = "") -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(node, Mapping):
        ref = node.get("reference")
        if isinstance(ref, str) and "/" in ref and not ref.startswith(("http://", "https://", "urn:")):
            found.append((path or "reference", ref))
        for k, v in node.items():
            sub_path = f"{path}.{k}" if path else str(k)
            found.extend(_extract_references(v, sub_path))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            found.extend(_extract_references(item, f"{path}[{idx}]"))
    return found


def validate_fhir_bundle_references(
    bundle_or_resources: Mapping[str, Any] | Sequence[Mapping[str, Any]],
) -> BundleValidationReport:
    """Check a FHIR Bundle (or resource list) for duplicate IDs and dangling internal references."""
    if isinstance(bundle_or_resources, Mapping):
        if bundle_or_resources.get("resourceType") != "Bundle":
            raise ValueError("mapping input must be a FHIR Bundle resource")
        entries = bundle_or_resources.get("entry") or []
        resources = [e["resource"] for e in entries if isinstance(e, Mapping) and isinstance(e.get("resource"), Mapping)]
    else:
        resources = [dict(r) for r in bundle_or_resources]

    known_targets: set[str] = set()
    duplicates: list[str] = []
    for res in resources:
        rtype = str(res.get("resourceType") or "").strip()
        rid = str(res.get("id") or "").strip()
        if rtype and rid:
            key = f"{rtype}/{rid}"
            if key in known_targets:
                duplicates.append(key)
            known_targets.add(key)

    dangling: list[dict[str, str]] = []
    for res in resources:
        src = f"{res.get('resourceType', 'Unknown')}/{res.get('id', '?')}"
        for path, ref in _extract_references(res):
            if ref not in known_targets:
                dangling.append({"source": src, "path": path, "reference": ref})

    digest = canonical_digest({
        "rules_version": FHIR_BUNDLE_RULES_VERSION,
        "resource_count": len(resources),
        "dangling_references": dangling,
        "duplicate_ids": sorted(set(duplicates)),
    })
    return BundleValidationReport(
        valid=(len(dangling) == 0 and len(duplicates) == 0),
        resource_count=len(resources),
        dangling_references=tuple(dangling),
        duplicate_ids=tuple(sorted(set(duplicates))),
        bundle_digest=digest,
    )


def iter_fhir_ndjson(source: str | Iterable[str]) -> Iterator[dict[str, Any]]:
    """Stream FHIR resources from NDJSON text or an iterable of lines."""
    lines = source.splitlines() if isinstance(source, str) else source
    for idx, raw_line in enumerate(lines, start=1):
        text = raw_line.strip()
        if not text:
            continue
        obj = json.loads(text)
        if not isinstance(obj, dict) or not obj.get("resourceType"):
            raise ValueError(f"NDJSON line {idx} must be a JSON object with resourceType")
        yield obj


def write_fhir_ndjson(resources: Iterable[Mapping[str, Any]]) -> str:
    """Serialize FHIR resources to deterministic NDJSON (one compact JSON object per line)."""
    lines: list[str] = []
    for idx, res in enumerate(resources):
        if not isinstance(res, Mapping) or not res.get("resourceType"):
            raise ValueError(f"resource at index {idx} must be a mapping with resourceType")
        lines.append(json.dumps(dict(res), ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return ("\n".join(lines) + "\n") if lines else ""


__all__ = [
    "BundleValidationReport",
    "FHIR_BUNDLE_RULES_VERSION",
    "SUPPORTED_BUNDLE_TYPES",
    "build_fhir_bundle",
    "iter_fhir_ndjson",
    "validate_fhir_bundle_references",
    "write_fhir_ndjson",
]
