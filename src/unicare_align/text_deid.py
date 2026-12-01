"""Zero-dependency, deterministic PII/PHI span de-identification for clinical free text.

Targets clinical notes, discharge summaries, and radiology/pathology reports
without ML or LLM dependencies, guaranteeing 100% replayable span offsets and
PHI-free audit receipts:

* Chinese 18-digit Resident ID card with GB 11643-1999 checksum verification
* Chinese 11-digit mobile phone numbers (boundary-checked)
* US SSN (NNN-NN-NNNN) and email addresses
* Labeled medical record / admission numbers (住院号 / 病历号 / MRN)
* Labeled patient names (患者姓名 / 姓名 / Patient Name)
* ISO-8601 and Chinese calendar dates (YYYY-MM-DD, YYYY/MM/DD, YYYY年MM月DD日)
* Optional caller-supplied ``custom_terms`` (e.g. known patient/clinician names
  from structured headers)
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Mapping, Sequence

from .deid import hmac_pseudonym
from .models import canonical_digest

TEXT_DEID_RULES_VERSION = "text-deid-0.1.0"

_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK = "10X98765432"

_RE_CN_ID = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
_RE_CN_MOBILE = re.compile(r"(?<!\d)(1[3-9]\d(?:[- ]?\d{4}){2})(?!\d)")
_RE_US_SSN = re.compile(r"(?<!\d)(\d{3}-\d{2}-\d{4})(?!\d)")
_RE_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_RE_MRN = re.compile(
    r"(?:住院号|病历号|门诊号|就诊号|MRN|Patient\s*ID)\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9_-]{3,24})",
    re.IGNORECASE,
)
_RE_LABELED_NAME = re.compile(
    r"(?:患者姓名|姓名|Patient\s*Name)\s*[:：]\s*([^\s,，。;；\n]{2,16})",
    re.IGNORECASE,
)
_RE_DATE = re.compile(
    r"(?<!\d)(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日)(?!\d)"
)


def is_valid_cn_id_card(candidate: str) -> bool:
    """Verify 18-digit Chinese Resident ID card via GB 11643-1999 MOD 11-2 checksum."""
    if len(candidate) != 18 or not candidate[:17].isdigit():
        return False
    total = sum(int(ch) * w for ch, w in zip(candidate[:17], _CN_ID_WEIGHTS))
    expected = _CN_ID_CHECK[total % 11]
    return candidate[17].upper() == expected


@dataclass(frozen=True)
class DeidSpan:
    """PHI-free audit record for a single redacted span in clinical text."""

    entity_type: str
    start: int
    end: int
    replacement: str
    rule_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "start": self.start,
            "end": self.end,
            "replacement": self.replacement,
            "rule_id": self.rule_id,
        }


@dataclass(frozen=True)
class TextDeidResult:
    """Redacted clinical text plus deterministic, PHI-free audit receipt."""

    redacted_text: str
    spans: tuple[DeidSpan, ...]
    entity_counts: Mapping[str, int]
    input_digest: str
    output_digest: str
    rules_version: str = TEXT_DEID_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "redacted_text": self.redacted_text,
            "spans": [s.to_dict() for s in self.spans],
            "entity_counts": dict(sorted(self.entity_counts.items())),
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
            "rules_version": self.rules_version,
        }


def _make_replacement(
    entity_type: str,
    raw_value: str,
    *,
    mode: str,
    secret: bytes | str | None,
    tenant_id: str | None,
) -> str:
    if mode == "placeholder":
        return f"[{entity_type}]"
    if mode == "hmac":
        if secret is None or not tenant_id:
            raise ValueError("mode='hmac' requires both secret and tenant_id")
        token = hmac_pseudonym(
            raw_value,
            secret=secret,
            tenant_id=tenant_id,
            namespace=f"text:{entity_type.lower()}",
            length=16,
        )[:12]
        return f"[{entity_type}:{token}]"
    raise ValueError(f"unsupported replacement mode: {mode!r} (expected 'placeholder' or 'hmac')")


def deidentify_text(
    text: str,
    *,
    mode: str = "placeholder",
    secret: bytes | str | None = None,
    tenant_id: str | None = None,
    redact_dates: bool = True,
    custom_terms: Sequence[str] = (),
) -> TextDeidResult:
    """Deterministically detect and redact PII/PHI spans in clinical free text."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if mode not in ("placeholder", "hmac"):
        raise ValueError(f"unsupported replacement mode: {mode!r}")

    candidates: list[tuple[int, int, str, str, str]] = []  # (start, end, entity_type, rule_id, raw)

    for m in _RE_CN_ID.finditer(text):
        raw = m.group(1)
        if is_valid_cn_id_card(raw):
            candidates.append((m.start(1), m.end(1), "CN_ID_CARD", "cn_id_checksum", raw))

    for m in _RE_CN_MOBILE.finditer(text):
        candidates.append((m.start(1), m.end(1), "CN_MOBILE", "cn_mobile_regex", m.group(1)))

    for m in _RE_US_SSN.finditer(text):
        candidates.append((m.start(1), m.end(1), "US_SSN", "us_ssn_regex", m.group(1)))

    for m in _RE_EMAIL.finditer(text):
        candidates.append((m.start(1), m.end(1), "EMAIL", "email_regex", m.group(1)))

    for m in _RE_MRN.finditer(text):
        candidates.append((m.start(1), m.end(1), "MRN", "labeled_mrn", m.group(1)))

    for m in _RE_LABELED_NAME.finditer(text):
        candidates.append((m.start(1), m.end(1), "NAME", "labeled_name", m.group(1)))

    if redact_dates:
        for m in _RE_DATE.finditer(text):
            candidates.append((m.start(1), m.end(1), "DATE", "date_regex", m.group(1)))

    for term in custom_terms:
        cleaned = str(term).strip()
        if not cleaned:
            continue
        start_pos = 0
        while True:
            idx = text.find(cleaned, start_pos)
            if idx == -1:
                break
            candidates.append((idx, idx + len(cleaned), "CUSTOM_PHI", "custom_term", cleaned))
            start_pos = idx + len(cleaned)

    # Deterministic overlap resolution: longest span first, then earliest start
    candidates.sort(key=lambda item: (-(item[1] - item[0]), item[0], item[2]))
    selected: list[tuple[int, int, str, str, str]] = []
    for cand in candidates:
        s, e = cand[0], cand[1]
        if any(not (e <= os_ or s >= oe_) for os_, oe_, _, _, _ in selected):
            continue
        selected.append(cand)
    selected.sort(key=lambda item: item[0])

    parts: list[str] = []
    spans: list[DeidSpan] = []
    counts: dict[str, int] = {}
    cursor = 0
    for s, e, etype, rule_id, raw in selected:
        parts.append(text[cursor:s])
        repl = _make_replacement(etype, raw, mode=mode, secret=secret, tenant_id=tenant_id)
        parts.append(repl)
        spans.append(DeidSpan(entity_type=etype, start=s, end=e, replacement=repl, rule_id=rule_id))
        counts[etype] = counts.get(etype, 0) + 1
        cursor = e
    parts.append(text[cursor:])
    redacted = "".join(parts)

    return TextDeidResult(
        redacted_text=redacted,
        spans=tuple(spans),
        entity_counts=counts,
        input_digest=sha256(text.encode("utf-8")).hexdigest(),
        output_digest=sha256(redacted.encode("utf-8")).hexdigest(),
    )


__all__ = [
    "DeidSpan",
    "TEXT_DEID_RULES_VERSION",
    "TextDeidResult",
    "deidentify_text",
    "is_valid_cn_id_card",
]
