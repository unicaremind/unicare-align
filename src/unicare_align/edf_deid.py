"""Zero-dependency EDF / EDF+ physiological waveform (ECG/EEG/PSG) header parser & de-identifier.

Implements the European Data Format (EDF / EDF+) 256-byte fixed-width ASCII
header specification using pure Python stdlib:

* Parses patient identification (bytes 8..88), recording identification
  (bytes 88..168), recording start date/time (bytes 168..184), and per-channel
  signal metadata without decoding or mutating raw waveform sample bytes.
* Deterministically pseudonymizes patient identifiers via tenant-scoped HMAC
  (``hmac_pseudonym``), scrubs patient name / birth date / admin code /
  technician / equipment PHI, and shifts recording start dates deterministically
  (``deterministic_date_shift``) while preserving signal headers and waveform
  sample bytes bit-for-bit.
* Emits PHI-free audit receipts with ``input_digest`` and ``output_digest``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import re
from typing import Any, Sequence

from .deid import compute_date_shift_days, deterministic_date_shift, hmac_pseudonym
from .models import canonical_digest

EDF_DEID_RULES_VERSION = "edf-deid-0.1.0"
_EDF_MAIN_HEADER_BYTES = 256
_EDF_SIGNAL_HEADER_BYTES = 256
_MONTH_ABBR = (
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
)


def _pad_ascii(text: str, width: int) -> bytes:
    raw = str(text or "").encode("ascii", errors="replace")[:width]
    return raw.ljust(width, b" ")


def _parse_edf_startdate(raw: str) -> date | None:
    """Parse EDF ``dd.mm.yy`` date (clipping 1985-2084 per EDF+ spec)."""
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{2})$", raw.strip())
    if not m:
        return None
    d, mo, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
    year = 1900 + yy if yy >= 85 else 2000 + yy
    try:
        return date(year, mo, d)
    except ValueError:
        return None


def _format_edf_startdate(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return f"{d.day:02d}.{d.month:02d}.{d.year % 100:02d}"


def _format_edf_plus_date(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return f"{d.day:02d}-{_MONTH_ABBR[d.month - 1]}-{d.year:04d}"


@dataclass(frozen=True)
class EdfHeader:
    """Parsed EDF / EDF+ header metadata (excluding raw waveform samples)."""

    version: str
    patient_id_raw: str
    recording_id_raw: str
    start_date: str
    start_time: str
    header_bytes: int
    reserved: str
    num_data_records: int
    record_duration_seconds: str
    num_signals: int
    signal_labels: tuple[str, ...]
    header_digest: str
    rules_version: str = EDF_DEID_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "start_date": self.start_date,
            "start_time": self.start_time,
            "header_bytes": self.header_bytes,
            "reserved": self.reserved,
            "num_data_records": self.num_data_records,
            "record_duration_seconds": self.record_duration_seconds,
            "num_signals": self.num_signals,
            "signal_labels": list(self.signal_labels),
            "header_digest": self.header_digest,
            "rules_version": self.rules_version,
        }


@dataclass(frozen=True)
class EdfDeidResult:
    """De-identified EDF binary plus PHI-free audit receipt."""

    deidentified_bytes: bytes
    pseudonymized_patient_id: str
    shifted_start_date: str
    date_shift_days: int
    signal_labels: tuple[str, ...]
    redacted_fields: tuple[str, ...]
    input_digest: str
    output_digest: str
    rules_version: str = EDF_DEID_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "pseudonymized_patient_id": self.pseudonymized_patient_id,
            "shifted_start_date": self.shifted_start_date,
            "date_shift_days": self.date_shift_days,
            "signal_labels": list(self.signal_labels),
            "redacted_fields": list(self.redacted_fields),
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
            "rules_version": self.rules_version,
        }


def parse_edf_header(raw_bytes: bytes) -> EdfHeader:
    """Parse an EDF / EDF+ binary header deterministically (fails closed on malformed input)."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValueError("raw_bytes must be bytes")
    data = bytes(raw_bytes)
    if len(data) < _EDF_MAIN_HEADER_BYTES:
        raise ValueError(
            f"EDF payload too short: expected >= {_EDF_MAIN_HEADER_BYTES} bytes, got {len(data)}"
        )

    def _field(start: int, end: int) -> str:
        return data[start:end].decode("ascii", errors="replace").strip()

    version = _field(0, 8)
    if version != "0":
        raise ValueError(f"unsupported EDF version {version!r} (expected '0')")

    patient_raw = _field(8, 88)
    recording_raw = _field(88, 168)
    start_date = _field(168, 176)
    start_time = _field(176, 184)
    try:
        header_bytes = int(_field(184, 192))
        num_records = int(_field(236, 244))
        num_signals = int(_field(252, 256))
    except ValueError as exc:
        raise ValueError(f"invalid numeric EDF header field: {exc}") from exc

    reserved = _field(192, 236)
    duration = _field(244, 252)

    expected_header_bytes = _EDF_MAIN_HEADER_BYTES + num_signals * _EDF_SIGNAL_HEADER_BYTES
    if num_signals < 0 or header_bytes < expected_header_bytes or len(data) < header_bytes:
        raise ValueError(
            f"malformed EDF header_bytes={header_bytes} for num_signals={num_signals} "
            f"(payload length={len(data)})"
        )

    labels: list[str] = []
    offset = _EDF_MAIN_HEADER_BYTES
    for i in range(num_signals):
        s = offset + i * 16
        labels.append(data[s : s + 16].decode("ascii", errors="replace").strip())

    header_digest = canonical_digest({
        "version": version,
        "header_bytes": header_bytes,
        "reserved": reserved,
        "num_data_records": num_records,
        "record_duration_seconds": duration,
        "num_signals": num_signals,
        "signal_labels": labels,
        "raw_header_sha256": sha256(data[:header_bytes]).hexdigest(),
    })
    return EdfHeader(
        version=version,
        patient_id_raw=patient_raw,
        recording_id_raw=recording_raw,
        start_date=start_date,
        start_time=start_time,
        header_bytes=header_bytes,
        reserved=reserved,
        num_data_records=num_records,
        record_duration_seconds=duration,
        num_signals=num_signals,
        signal_labels=tuple(labels),
        header_digest=header_digest,
    )


def _extract_edf_patient_code_and_sex(patient_id_raw: str) -> tuple[str, str]:
    parts = [p for p in patient_id_raw.split() if p]
    if not parts:
        return "UNKNOWN", "X"
    code = parts[0]
    sex = parts[1].upper() if len(parts) >= 2 and parts[1].upper() in {"M", "F", "X"} else "X"
    return code, sex


def deidentify_edf_bytes(
    raw_bytes: bytes,
    *,
    secret: bytes | str,
    tenant_id: str,
    patient_id_override: str | None = None,
    max_shift_days: int = 365,
    keep_sex: bool = True,
) -> EdfDeidResult:
    """De-identify an EDF / EDF+ binary header while preserving signal samples bit-for-bit."""
    if not str(tenant_id or "").strip():
        raise ValueError("tenant_id is required")
    header = parse_edf_header(raw_bytes)
    data = bytes(raw_bytes)

    raw_patient_code, raw_sex = _extract_edf_patient_code_and_sex(header.patient_id_raw)
    linkage_key = str(patient_id_override or raw_patient_code).strip() or "UNKNOWN"

    pseudo_pid = "PAT_" + hmac_pseudonym(
        linkage_key,
        secret=secret,
        tenant_id=tenant_id,
        namespace="edf:patient",
        length=16,
    )
    sex_out = raw_sex if keep_sex else "X"
    new_patient_field = f"{pseudo_pid} {sex_out} X X"

    parsed_start = _parse_edf_startdate(header.start_date)
    if parsed_start is not None:
        iso_orig = parsed_start.isoformat()
        shift_days = compute_date_shift_days(
            linkage_key,
            secret=secret,
            tenant_id=tenant_id,
            max_shift_days=max_shift_days,
        )
        shifted_iso = deterministic_date_shift(
            iso_orig,
            subject_key=linkage_key,
            secret=secret,
            tenant_id=tenant_id,
            max_shift_days=max_shift_days,
        )
        new_start_date = _format_edf_startdate(shifted_iso)
        new_recording_field = f"Startdate {_format_edf_plus_date(shifted_iso)} X X X"
    else:
        shift_days = 0
        new_start_date = "01.01.85"
        new_recording_field = "Startdate X X X X"

    # Rebuild ONLY the 256-byte main header; signal headers & waveform samples stay byte-identical
    out_buf = bytearray(data)
    out_buf[8:88] = _pad_ascii(new_patient_field, 80)
    out_buf[88:168] = _pad_ascii(new_recording_field, 80)
    out_buf[168:176] = _pad_ascii(new_start_date, 8)
    deid_bytes = bytes(out_buf)

    redacted = (
        "local_patient_identification",
        "local_recording_identification",
        "startdate_of_recording",
    )
    return EdfDeidResult(
        deidentified_bytes=deid_bytes,
        pseudonymized_patient_id=pseudo_pid,
        shifted_start_date=new_start_date,
        date_shift_days=shift_days,
        signal_labels=header.signal_labels,
        redacted_fields=redacted,
        input_digest=sha256(data).hexdigest(),
        output_digest=sha256(deid_bytes).hexdigest(),
    )


def build_edf_bytes(
    *,
    patient_id_field: str = "PAT001 M 12-APR-1985 DOE_JOHN",
    recording_id_field: str = "Startdate 01-NOV-2026 HOSP_01 TECH_LI ECG_DEV_9",
    start_date: str = "01.11.26",
    start_time: str = "08.30.00",
    reserved: str = "EDF+C",
    num_data_records: int = 1,
    record_duration_seconds: str = "1",
    signal_labels: Sequence[str] = ("ECG II", "PLETH"),
    sample_payload: bytes = b"\x00\x01\x02\x03",
) -> bytes:
    """Build a minimal spec-compliant EDF / EDF+ binary for tests and cookbooks."""
    ns = len(signal_labels)
    header_bytes = _EDF_MAIN_HEADER_BYTES + ns * _EDF_SIGNAL_HEADER_BYTES

    main = bytearray()
    main += _pad_ascii("0", 8)
    main += _pad_ascii(patient_id_field, 80)
    main += _pad_ascii(recording_id_field, 80)
    main += _pad_ascii(start_date, 8)
    main += _pad_ascii(start_time, 8)
    main += _pad_ascii(str(header_bytes), 8)
    main += _pad_ascii(reserved, 44)
    main += _pad_ascii(str(num_data_records), 8)
    main += _pad_ascii(record_duration_seconds, 8)
    main += _pad_ascii(str(ns), 4)
    assert len(main) == _EDF_MAIN_HEADER_BYTES

    sig = bytearray()
    for lbl in signal_labels:
        sig += _pad_ascii(lbl, 16)
    sig += b" " * (80 * ns)  # transducer
    for _ in range(ns):
        sig += _pad_ascii("uV", 8)  # physical dimension
    for _ in range(ns):
        sig += _pad_ascii("-500", 8)  # physical min
    for _ in range(ns):
        sig += _pad_ascii("500", 8)  # physical max
    for _ in range(ns):
        sig += _pad_ascii("-32768", 8)  # digital min
    for _ in range(ns):
        sig += _pad_ascii("32767", 8)  # digital max
    sig += b" " * (80 * ns)  # prefiltering
    for _ in range(ns):
        sig += _pad_ascii("2", 8)  # samples per record
    sig += b" " * (32 * ns)  # reserved
    assert len(sig) == ns * _EDF_SIGNAL_HEADER_BYTES

    return bytes(main) + bytes(sig) + bytes(sample_payload)


__all__ = [
    "EDF_DEID_RULES_VERSION",
    "EdfDeidResult",
    "EdfHeader",
    "build_edf_bytes",
    "deidentify_edf_bytes",
    "parse_edf_header",
]
