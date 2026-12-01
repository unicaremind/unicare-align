"""Portable format standardization rules with no terminology dependency."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Any, Mapping

from .models import canonical_digest
from .validation import FieldSpec, RecordRejection, validate_records
from .units import standardize_units


DATE_FIELDS = ("date", "datetime", "timestamp", "created_at", "updated_at", "birth_date")
BOOLEAN_FIELDS = ("active", "enabled", "is_active", "is_enabled", "deleted")
GENDER_FIELDS = ("gender", "sex")
# Frozen replay profile, exact legacy ISO8601 mapper profile, and corrected ISO8601.
FORMAT_PROFILES = ("portable-v1", "unicareos-iso8601-v1", "iso8601-v2")
BATCH_RULES_VERSIONS: Mapping[str, str] = {
    "portable-v1": "format-units-0.1.0",
    "unicareos-iso8601-v1": "format-units-legacy-0.1.0",
    "iso8601-v2": "format-units-0.2.0",
}
_BATCH_RULES = BATCH_RULES_VERSIONS
_LEGACY_DATE_PATTERNS = (
    (r"(\d{4})-(\d{2})-(\d{2})", "%Y-%m-%d"),
    (r"(\d{2})/(\d{2})/(\d{4})", "%m/%d/%Y"),
    (r"(\d{4})/(\d{2})/(\d{2})", "%Y/%m/%d"),
    (r"(\d{2})-(\d{2})-(\d{4})", "%d-%m-%Y"),
    (r"(\d{8})", "%Y%m%d"),
)


def _validate_format_profile(profile: str) -> None:
    if profile not in FORMAT_PROFILES:
        raise ValueError("unsupported format_profile")

TRUE_VALUES = {"true", "yes", "y", "1", "t", "on", "enabled", "是", "真"}
FALSE_VALUES = {"false", "no", "n", "0", "f", "off", "disabled", "否", "假"}
MALE_VALUES = {"male", "m", "man", "男", "男性"}
FEMALE_VALUES = {"female", "f", "woman", "女", "女性"}
OTHER_VALUES = {"other", "o", "unknown", "u", "其他", "未知"}


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%d-%m-%Y", "%Y%m%d", "%m-%d-%Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_legacy_datetime(value: Any) -> datetime | None:
    # FormatMapper.format_record stringifies nonempty date values before parsing.
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for pattern, fmt in _LEGACY_DATE_PATTERNS:
        if re.match(pattern, text):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None


def _format_datetime(value: Any, profile: str) -> str | None:
    if profile == "portable-v1":
        parsed = _parse_datetime(value)
    else:
        # New normalization accepts the same input forms as the legacy mapper.
        parsed = _parse_legacy_datetime(value)
    if parsed is None:
        return None
    if profile != "iso8601-v2":
        return parsed.isoformat() + "Z"
    # Preserve explicit offsets and unknown (naive) timezone. Never invent UTC.
    text = parsed.isoformat()
    return text[:-6] + "Z" if text.endswith("+00:00") else text


def standardize_record(
    record: Mapping[str, Any], *, format_profile: str = "portable-v1",
) -> dict[str, Any]:
    """Return a new record under an explicit versioned format profile.

    The default retains historical portable output. Choose iso8601-v2 to avoid
    duplicate timezone suffixes; unicareos-iso8601-v1 reproduces the old mapper.
    """
    _validate_format_profile(format_profile)
    standardized = dict(record)
    for field in DATE_FIELDS:
        if field in standardized and standardized[field]:
            normalized = _format_datetime(standardized[field], format_profile)
            if normalized:
                standardized[field] = normalized
    for field in BOOLEAN_FIELDS:
        if field not in standardized or standardized[field] is None:
            continue
        value = str(standardized[field]).lower().strip()
        if value in TRUE_VALUES:
            standardized[field] = True
        elif value in FALSE_VALUES:
            standardized[field] = False
    gender_fields = GENDER_FIELDS if format_profile == "portable-v1" else (
        ("gender",) if "gender" in record else ("sex",)
    )
    for field in gender_fields:
        if field not in standardized or not standardized[field]:
            continue
        value = str(standardized[field]).lower().strip()
        if value in MALE_VALUES:
            standardized[field] = "male"
        elif value in FEMALE_VALUES:
            standardized[field] = "female"
        elif value in OTHER_VALUES:
            standardized[field] = "other"
    return standardized


# --- Record formatting with conversion counts and datetime targets --------------------

# The two profiles a host can select for record formatting (portable-v1 is batch replay only).
RECORD_FORMAT_PROFILES = ("unicareos-iso8601-v1", "iso8601-v2")
DATETIME_TARGETS = ("iso8601", "iso_date", "iso_time", "unix_timestamp")


@dataclass(frozen=True)
class FormatResult:
    """``record``: a shallow copy with formatted fields. ``conversions``: per kind
    (``datetime``, ``boolean``, ``enum``), how many fields were normalized."""

    record: dict[str, Any]
    conversions: dict[str, int]


def _record_profile(format_profile: str) -> None:
    if format_profile not in RECORD_FORMAT_PROFILES:
        raise ValueError("unsupported format_profile")


def parse_datetime(value: Any) -> datetime | None:
    """ISO 8601 (``Z`` accepted) or one of the UniCareOS date patterns
    (``YYYY-MM-DD``, ``MM/DD/YYYY``, ``YYYY/MM/DD``, ``DD-MM-YYYY``, ``YYYYMMDD``).
    Anything else, including a non-string or empty value, is ``None``."""
    if not value or not isinstance(value, str):
        return None
    return _parse_legacy_datetime(value)


def render_datetime(
    value: datetime, *, target: str = "iso8601", format_profile: str = "unicareos-iso8601-v1",
) -> str | None:
    """Render a datetime for ``target``.

    ``unicareos-iso8601-v1`` reproduces the UniCareOS FormatMapper: ``iso8601`` is
    ``isoformat() + "Z"`` even when an offset is present, and ``unix_timestamp`` of a
    naive value uses the process's local timezone. ``iso8601-v2`` writes one ``Z`` for a
    zero offset, keeps other offsets and naive values as they are, and returns ``None``
    (do not convert) for ``unix_timestamp`` of a naive value rather than invent a zone.
    """
    _record_profile(format_profile)
    if target not in DATETIME_TARGETS:
        raise ValueError("unsupported datetime target")
    if target == "iso8601":
        if format_profile == "unicareos-iso8601-v1":
            return value.isoformat() + "Z"
        text = value.isoformat()
        return text[:-6] + "Z" if text.endswith("+00:00") else text
    if target == "iso_date":
        return value.strftime("%Y-%m-%d")
    if target == "iso_time":
        return value.strftime("%H:%M:%S")
    if format_profile == "iso8601-v2" and value.utcoffset() is None:
        return None
    return str(int(value.timestamp()))


def normalize_boolean(value: Any) -> bool | None:
    """A bool as is; otherwise the trimmed, lowercased text against the true/false
    vocabularies (English and Chinese). ``None`` when it matches neither."""
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).lower().strip()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return None


def normalize_gender(value: Any) -> str | None:
    """``male``, ``female`` or ``other`` from a non-empty string; otherwise ``None``."""
    if not value or not isinstance(value, str):
        return None
    text = value.lower().strip()
    if text in MALE_VALUES:
        return "male"
    if text in FEMALE_VALUES:
        return "female"
    if text in OTHER_VALUES:
        return "other"
    return None


def format_record(
    record: Mapping[str, Any], *, format_profile: str = "unicareos-iso8601-v1",
    datetime_target: str = "iso8601",
) -> FormatResult:
    """Normalize date, boolean and gender fields and count what was normalized.

    Date fields (``DATE_FIELDS``) with a truthy value are stringified, parsed with
    ``parse_datetime`` and rendered for ``datetime_target``; boolean fields that are
    not ``None`` go through ``normalize_boolean``; ``gender`` (or ``sex`` when there is
    no ``gender``) through ``normalize_gender``. Values that do not normalize are kept.
    """
    _record_profile(format_profile)
    if datetime_target not in DATETIME_TARGETS:
        raise ValueError("unsupported datetime target")
    formatted = dict(record)
    conversions: dict[str, int] = {}
    for field in DATE_FIELDS:
        if field in record and record[field]:
            parsed = parse_datetime(str(record[field]))
            rendered = None if parsed is None else render_datetime(
                parsed, target=datetime_target, format_profile=format_profile)
            if rendered is not None:
                formatted[field] = rendered
                conversions["datetime"] = conversions.get("datetime", 0) + 1
    for field in BOOLEAN_FIELDS:
        if field in record and record[field] is not None:
            normalized = normalize_boolean(record[field])
            if normalized is not None:
                formatted[field] = normalized
                conversions["boolean"] = conversions.get("boolean", 0) + 1
    if "gender" in record or "sex" in record:
        field = "gender" if "gender" in record else "sex"
        gender = normalize_gender(str(record[field]))
        if gender:
            formatted[field] = gender
            conversions["enum"] = conversions.get("enum", 0) + 1
    return FormatResult(record=formatted, conversions=conversions)


def standardize_records(
    records: list[Mapping[str, Any]], *, format_profile: str = "portable-v1",
) -> list[dict[str, Any]]:
    _validate_format_profile(format_profile)
    return [standardize_record(record, format_profile=format_profile) for record in records]


@dataclass(frozen=True)
class BatchStandardizationResult:
    records: tuple[dict[str, Any], ...]
    rejected_records: tuple[RecordRejection, ...]
    input_digest: str
    output_digest: str
    rules_version: str = "format-units-0.1.0"

    @property
    def status(self) -> str:
        if not self.records:
            return "blocked" if self.rejected_records else "completed"
        return "partial" if self.rejected_records else "completed"


def standardize_batch(
    records: list[Mapping[str, Any]],
    *,
    profile: tuple[FieldSpec, ...] = (),
    format_profile: str = "portable-v1",
) -> BatchStandardizationResult:
    """Validate then standardize a batch without persistence or review routing."""
    _validate_format_profile(format_profile)
    input_digest = canonical_digest(records)
    if profile:
        validation = validate_records(records, profile)
        valid = validation.valid_records
        rejected = validation.rejected_records
    else:
        valid = tuple(records)
        rejected = ()
    output = tuple(standardize_units(standardize_record(record, format_profile=format_profile))
                   for record in valid)
    return BatchStandardizationResult(
        records=output,
        rejected_records=tuple(rejected),
        input_digest=input_digest,
        output_digest=canonical_digest(output),
        rules_version=_BATCH_RULES[format_profile],
    )
