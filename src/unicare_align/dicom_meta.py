"""Zero-dependency DICOM Part 10 metadata header parser and deterministic de-identifier.

Reads DICOM Part 10 binary headers (128-byte preamble + ``DICM`` magic) using
only Python's standard library ``struct`` module, stopping before Pixel Data
``(7FE0,0010)`` so large imaging payloads are never loaded into memory.

Provides deterministic PS3.15-aligned metadata de-identification:
- Remaps ``StudyInstanceUID``, ``SeriesInstanceUID``, ``SOPInstanceUID`` to
  valid ISO/IEC 9834-8 ``2.25.<int>`` UIDs via tenant-scoped HMAC-SHA256
  (preserving study/series hierarchy without leaking original UIDs).
- Drops/redacts direct identifiers (``PatientName``, ``InstitutionName``,
  ``ReferringPhysicianName``), pseudonymizes ``PatientID``, and shifts
  ``PatientBirthDate`` / ``StudyDate`` deterministically per patient.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import hashlib
import hmac
import struct
from typing import Any, Mapping

from .deid import compute_date_shift_days, hmac_pseudonym
from .models import canonical_digest

DICOM_META_RULES_VERSION = "dicom-meta-0.1.0"

# Explicit VR types with 2 reserved bytes + 4-byte length
_LONG_VRS = frozenset({b"OB", b"OD", b"OF", b"OL", b"OW", b"SQ", b"UC", b"UN", b"UR", b"UT"})
_KNOWN_VRS = _LONG_VRS | frozenset({
    b"AE", b"AS", b"AT", b"CS", b"DA", b"DS", b"DT", b"FL", b"FD",
    b"IS", b"LO", b"LT", b"PN", b"SH", b"SL", b"SS", b"ST", b"TM",
    b"UI", b"UL", b"US",
})

# Standard DICOM tag dictionary: (group, element) -> keyword
DICOM_TAG_KEYWORDS: dict[tuple[int, int], str] = {
    (0x0002, 0x0010): "TransferSyntaxUID",
    (0x0008, 0x0018): "SOPInstanceUID",
    (0x0008, 0x0020): "StudyDate",
    (0x0008, 0x0030): "StudyTime",
    (0x0008, 0x0050): "AccessionNumber",
    (0x0008, 0x0060): "Modality",
    (0x0008, 0x0080): "InstitutionName",
    (0x0008, 0x0090): "ReferringPhysicianName",
    (0x0008, 0x1030): "StudyDescription",
    (0x0008, 0x103E): "SeriesDescription",
    (0x0010, 0x0010): "PatientName",
    (0x0010, 0x0020): "PatientID",
    (0x0010, 0x0030): "PatientBirthDate",
    (0x0010, 0x0040): "PatientSex",
    (0x0010, 0x1010): "PatientAge",
    (0x0020, 0x000D): "StudyInstanceUID",
    (0x0020, 0x000E): "SeriesInstanceUID",
}

_UID_TAGS = frozenset({"SOPInstanceUID", "StudyInstanceUID", "SeriesInstanceUID"})
_REDACT_TAGS = frozenset({"PatientName", "InstitutionName", "ReferringPhysicianName", "AccessionNumber"})
_DATE_TAGS = frozenset({"PatientBirthDate", "StudyDate"})


@dataclass(frozen=True)
class DicomHeader:
    """Parsed DICOM Part 10 metadata tags (excluding pixel data)."""

    tags: Mapping[str, str]
    raw_tag_count: int
    transfer_syntax_uid: str | None
    header_digest: str
    rules_version: str = DICOM_META_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "tags": dict(sorted(self.tags.items())),
            "raw_tag_count": self.raw_tag_count,
            "transfer_syntax_uid": self.transfer_syntax_uid,
            "header_digest": self.header_digest,
            "rules_version": self.rules_version,
        }


@dataclass(frozen=True)
class DicomDeidResult:
    """De-identified DICOM metadata tags plus PHI-free audit receipt."""

    tags: Mapping[str, str]
    actions_applied: tuple[tuple[str, str], ...]
    profile: str
    input_digest: str
    output_digest: str
    rules_version: str = DICOM_META_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "tags": dict(sorted(self.tags.items())),
            "actions_applied": [list(item) for item in self.actions_applied],
            "profile": self.profile,
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
            "rules_version": self.rules_version,
        }


def _tag_label(group: int, element: int) -> str:
    return DICOM_TAG_KEYWORDS.get((group, element), f"{group:04X},{element:04X}")


def parse_dicom_header(data: bytes) -> DicomHeader:
    """Parse DICOM Part 10 metadata tags from ``data`` without loading Pixel Data."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 132:
        raise ValueError("DICOM Part 10 input must be at least 132 bytes")
    if data[128:132] != b"DICM":
        raise ValueError("missing DICOM Part 10 'DICM' magic header at offset 128")

    offset = 132
    length = len(data)
    tags: dict[str, str] = {}
    raw_count = 0
    implicit_vr = False

    while offset + 8 <= length:
        group, element = struct.unpack_from("<HH", data, offset)
        offset += 4
        # Stop immediately at Pixel Data (7FE0,0010)
        if (group, element) == (0x7FE0, 0x0010):
            break

        # Group 0002 (File Meta Information) is always Explicit VR Little Endian
        use_explicit = (group == 0x0002) or (not implicit_vr)
        if use_explicit:
            vr = bytes(data[offset:offset + 2])
            if vr in _KNOWN_VRS:
                offset += 2
                if vr in _LONG_VRS:
                    if offset + 6 > length:
                        break
                    offset += 2  # reserved
                    val_len = struct.unpack_from("<I", data, offset)[0]
                    offset += 4
                else:
                    if offset + 2 > length:
                        break
                    val_len = struct.unpack_from("<H", data, offset)[0]
                    offset += 2
            else:
                # Fallback to implicit VR
                val_len = struct.unpack_from("<I", data, offset)[0]
                offset += 4
        else:
            val_len = struct.unpack_from("<I", data, offset)[0]
            offset += 4

        if val_len == 0xFFFFFFFF or offset + val_len > length:
            break
        raw_val = bytes(data[offset:offset + val_len])
        offset += val_len
        raw_count += 1

        # Skip group length tags (xxxx,0000)
        if element == 0x0000:
            continue

        decoded = raw_val.decode("utf-8", errors="replace").rstrip("\x00 ").strip()
        label = _tag_label(group, element)
        tags[label] = decoded

        if (group, element) == (0x0002, 0x0010):
            implicit_vr = (decoded == "1.2.840.10008.1.2")

    ts_uid = tags.get("TransferSyntaxUID")
    return DicomHeader(
        tags=tags,
        raw_tag_count=raw_count,
        transfer_syntax_uid=ts_uid,
        header_digest=canonical_digest(tags),
    )


def build_dicom_part10_bytes(
    tags: Mapping[tuple[int, int], tuple[str, str]],
) -> bytes:
    """Build a minimal valid Explicit VR Little Endian DICOM Part 10 byte header."""
    out = bytearray(128)
    out.extend(b"DICM")
    for (group, element) in sorted(tags):
        vr_str, value_str = tags[(group, element)]
        vr = vr_str.encode("ascii")
        raw = value_str.encode("utf-8")
        if len(raw) % 2 == 1:
            raw += b"\x00" if vr == b"UI" else b" "
        out.extend(struct.pack("<HH", group, element))
        out.extend(vr)
        if vr in _LONG_VRS:
            out.extend(b"\x00\x00")
            out.extend(struct.pack("<I", len(raw)))
        else:
            out.extend(struct.pack("<H", len(raw)))
        out.extend(raw)
    return bytes(out)


def _deterministic_dicom_uid(original_uid: str, *, secret: bytes, tenant_id: str, tag_name: str) -> str:
    digest = hmac.new(
        secret,
        f"{tenant_id}|dicom_uid|{tag_name}|{original_uid}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    # Valid ISO/IEC 9834-8 2.25.<128-bit unsigned int> UID (max 64 chars)
    num = int.from_bytes(digest[:16], "big")
    return f"2.25.{num}"


def _shift_dicom_date(raw_da: str, days: int) -> str:
    cleaned = raw_da.strip()
    if len(cleaned) == 8 and cleaned.isdigit():
        dt = date(int(cleaned[0:4]), int(cleaned[4:6]), int(cleaned[6:8]))
        return (dt + timedelta(days=days)).strftime("%Y%m%d")
    return "19000101"


def deidentify_dicom_header(
    header: DicomHeader,
    *,
    secret: bytes | str,
    tenant_id: str,
    profile: str = "dicom-basic-profile",
    max_shift_days: int = 365,
) -> DicomDeidResult:
    """Deterministically de-identify a parsed ``DicomHeader`` per PS3.15 concepts."""
    key = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if len(key) < 16:
        raise ValueError("secret must be at least 16 bytes")
    tenant = tenant_id.strip()
    if not tenant:
        raise ValueError("tenant_id is required")

    subject_seed = header.tags.get("PatientID") or header.tags.get("StudyInstanceUID") or "anonymous"
    shift_days = compute_date_shift_days(
        subject_seed, secret=key, tenant_id=tenant, max_shift_days=max_shift_days
    )

    out_tags: dict[str, str] = {}
    actions: list[tuple[str, str]] = []
    for tag, value in sorted(header.tags.items()):
        if tag in _REDACT_TAGS:
            actions.append((tag, "drop"))
            continue
        if tag == "PatientID" and value:
            out_tags[tag] = hmac_pseudonym(value, secret=key, tenant_id=tenant, namespace="dicom_patient_id")
            actions.append((tag, "hmac"))
        elif tag in _UID_TAGS and value:
            out_tags[tag] = _deterministic_dicom_uid(value, secret=key, tenant_id=tenant, tag_name=tag)
            actions.append((tag, "remap_uid"))
        elif tag in _DATE_TAGS and value:
            out_tags[tag] = _shift_dicom_date(value, shift_days)
            actions.append((tag, "date_shift"))
        else:
            out_tags[tag] = value

    return DicomDeidResult(
        tags=out_tags,
        actions_applied=tuple(actions),
        profile=profile,
        input_digest=header.header_digest,
        output_digest=canonical_digest(out_tags),
    )


__all__ = [
    "DICOM_META_RULES_VERSION",
    "DICOM_TAG_KEYWORDS",
    "DicomDeidResult",
    "DicomHeader",
    "build_dicom_part10_bytes",
    "deidentify_dicom_header",
    "parse_dicom_header",
]
