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
* Optional hybrid NER plugin protocol (``PhiSpanDetector``) that unions
  external ML/Presidio/LLM spans with built-in deterministic rules without
  introducing any runtime dependency
* Built-in PHI-free Precision / Recall / F1 / F2 evaluation harness
  (``evaluate_text_deid``) for auditing rule-only vs. hybrid recall
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .deid import hmac_pseudonym
from .models import canonical_digest

TEXT_DEID_RULES_VERSION = "text-deid-0.2.0"

_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK = "10X98765432"

_RE_CN_ID = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
_RE_CN_MOBILE = re.compile(r"(?<!\d)(1[3-9]\d(?:[- ]?\d{4}){2})(?!\d)")
_RE_US_SSN = re.compile(r"(?<!\d)(\d{3}-\d{2}-\d{4})(?!\d)")
_RE_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.-])"
)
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
class DetectedSpan:
    """Candidate PHI span returned by an external NER/LLM/Presidio detector."""

    entity_type: str
    start: int
    end: int
    rule_id: str = "external_ner"
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if not str(self.entity_type or "").strip():
            raise ValueError("DetectedSpan.entity_type must be non-empty")
        if self.start < 0 or self.end <= self.start:
            raise ValueError(
                f"DetectedSpan requires 0 <= start < end, got ({self.start}, {self.end})"
            )
        if not (0.0 <= float(self.confidence) <= 1.0):
            raise ValueError(
                f"DetectedSpan.confidence must be in [0.0, 1.0], got {self.confidence!r}"
            )


@runtime_checkable
class PhiSpanDetector(Protocol):
    """Zero-dependency plugin protocol for external NER/Presidio/LLM PHI detectors."""

    def detect(self, text: str) -> Sequence[DetectedSpan]:
        ...


@dataclass(frozen=True)
class DeidSpan:
    """PHI-free audit record for a single redacted span in clinical text."""

    entity_type: str
    start: int
    end: int
    replacement: str
    rule_id: str
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "entity_type": self.entity_type,
            "start": self.start,
            "end": self.end,
            "replacement": self.replacement,
            "rule_id": self.rule_id,
        }
        if self.confidence < 1.0:
            out["confidence"] = round(float(self.confidence), 6)
        return out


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
    extra_detectors: Sequence[PhiSpanDetector] = (),
    min_confidence: float = 0.0,
) -> TextDeidResult:
    """Deterministically detect and redact PII/PHI spans in clinical free text.

    When ``extra_detectors`` are supplied, their spans (filtered by
    ``min_confidence``) are unioned with built-in deterministic regex/checksum
    rules so adding NER never reduces deterministic identifier coverage.
    """
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if mode not in ("placeholder", "hmac"):
        raise ValueError(f"unsupported replacement mode: {mode!r}")
    if not (0.0 <= float(min_confidence) <= 1.0):
        raise ValueError(f"min_confidence must be in [0.0, 1.0], got {min_confidence!r}")

    # (start, end, entity_type, rule_id, raw, confidence)
    candidates: list[tuple[int, int, str, str, str, float]] = []

    for m in _RE_CN_ID.finditer(text):
        raw = m.group(1)
        if is_valid_cn_id_card(raw):
            candidates.append((m.start(1), m.end(1), "CN_ID_CARD", "cn_id_checksum", raw, 1.0))

    for m in _RE_CN_MOBILE.finditer(text):
        candidates.append((m.start(1), m.end(1), "CN_MOBILE", "cn_mobile_regex", m.group(1), 1.0))

    for m in _RE_US_SSN.finditer(text):
        candidates.append((m.start(1), m.end(1), "US_SSN", "us_ssn_regex", m.group(1), 1.0))

    for m in _RE_EMAIL.finditer(text):
        candidates.append((m.start(1), m.end(1), "EMAIL", "email_regex", m.group(1), 1.0))

    for m in _RE_MRN.finditer(text):
        candidates.append((m.start(1), m.end(1), "MRN", "labeled_mrn", m.group(1), 1.0))

    for m in _RE_LABELED_NAME.finditer(text):
        candidates.append((m.start(1), m.end(1), "NAME", "labeled_name", m.group(1), 1.0))

    if redact_dates:
        for m in _RE_DATE.finditer(text):
            candidates.append((m.start(1), m.end(1), "DATE", "date_regex", m.group(1), 1.0))

    for term in custom_terms:
        cleaned = str(term).strip()
        if not cleaned:
            continue
        start_pos = 0
        while True:
            idx = text.find(cleaned, start_pos)
            if idx == -1:
                break
            candidates.append((idx, idx + len(cleaned), "CUSTOM_PHI", "custom_term", cleaned, 1.0))
            start_pos = idx + len(cleaned)

    text_len = len(text)
    for detector in extra_detectors:
        for span in detector.detect(text):
            if not isinstance(span, DetectedSpan):
                raise TypeError(f"extra_detectors must yield DetectedSpan, got {type(span).__name__}")
            if span.end > text_len:
                raise ValueError(
                    f"external detector span ({span.start}, {span.end}) exceeds text length {text_len}"
                )
            if float(span.confidence) < float(min_confidence):
                continue
            candidates.append((
                span.start,
                span.end,
                span.entity_type.strip().upper(),
                span.rule_id,
                text[span.start:span.end],
                float(span.confidence),
            ))

    # Deterministic overlap resolution: longest span first, earliest start, highest confidence, entity_type
    candidates.sort(key=lambda item: (-(item[1] - item[0]), item[0], -item[5], item[2]))
    selected: list[tuple[int, int, str, str, str, float]] = []
    for cand in candidates:
        s, e = cand[0], cand[1]
        if any(not (e <= os_ or s >= oe_) for os_, oe_, _, _, _, _ in selected):
            continue
        selected.append(cand)
    selected.sort(key=lambda item: item[0])

    parts: list[str] = []
    spans: list[DeidSpan] = []
    counts: dict[str, int] = {}
    cursor = 0
    for s, e, etype, rule_id, raw, conf in selected:
        parts.append(text[cursor:s])
        repl = _make_replacement(etype, raw, mode=mode, secret=secret, tenant_id=tenant_id)
        parts.append(repl)
        spans.append(
            DeidSpan(
                entity_type=etype,
                start=s,
                end=e,
                replacement=repl,
                rule_id=rule_id,
                confidence=conf,
            )
        )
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


# ── PHI De-Identification Evaluation Harness (Precision / Recall / F1 / F2) ──


@dataclass(frozen=True)
class GoldPhiSpan:
    """Ground-truth PHI span for de-identification benchmarking."""

    entity_type: str
    start: int
    end: int


@dataclass(frozen=True)
class GoldPhiSample:
    """Single gold-labeled clinical text sample for PHI evaluation."""

    sample_id: str
    text: str
    gold_spans: tuple[GoldPhiSpan, ...]


@dataclass(frozen=True)
class EntityEvalMetrics:
    """Per-entity Precision / Recall / F1 / F2 metrics."""

    entity_type: str
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    f1: float
    f2: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": round(self.precision, 6),
            "recall": round(self.recall, 6),
            "f1": round(self.f1, 6),
            "f2": round(self.f2, 6),
        }


@dataclass(frozen=True)
class TextDeidEvalReport:
    """PHI-free deterministic evaluation report (micro + per-entity Precision/Recall/F1/F2)."""

    sample_count: int
    match_mode: str
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    f1: float
    f2: float
    by_entity: Mapping[str, EntityEvalMetrics]
    report_digest: str
    rules_version: str = TEXT_DEID_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_count": self.sample_count,
            "match_mode": self.match_mode,
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": round(self.precision, 6),
            "recall": round(self.recall, 6),
            "f1": round(self.f1, 6),
            "f2": round(self.f2, 6),
            "by_entity": {k: v.to_dict() for k, v in sorted(self.by_entity.items())},
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def _compute_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float, float]:
    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    f2 = (5 * precision * recall / (4 * precision + recall)) if (4 * precision + recall) > 0 else 0.0
    return precision, recall, f1, f2


def _spans_match(
    pred: DeidSpan,
    gold: GoldPhiSpan,
    *,
    match_mode: str,
    strict_entity_type: bool,
) -> bool:
    if strict_entity_type and pred.entity_type.upper() != gold.entity_type.upper():
        return False
    if match_mode == "exact":
        return pred.start == gold.start and pred.end == gold.end
    if match_mode == "overlap":
        return not (pred.end <= gold.start or pred.start >= gold.end)
    raise ValueError(f"unsupported match_mode: {match_mode!r} (expected 'overlap' or 'exact')")


def evaluate_text_deid(
    samples: Sequence[GoldPhiSample],
    *,
    match_mode: str = "overlap",
    strict_entity_type: bool = False,
    mode: str = "placeholder",
    secret: bytes | str | None = None,
    tenant_id: str | None = None,
    redact_dates: bool = True,
    custom_terms: Sequence[str] = (),
    extra_detectors: Sequence[PhiSpanDetector] = (),
    min_confidence: float = 0.0,
) -> TextDeidEvalReport:
    """Evaluate rule-only or hybrid NER ``deidentify_text`` on gold-labeled samples.

    Produces a PHI-free report with micro and per-entity Precision, Recall, F1,
    and F2 (recall-weighted, standard for clinical PHI de-identification audits).
    """
    if match_mode not in ("overlap", "exact"):
        raise ValueError(f"unsupported match_mode: {match_mode!r}")

    total_tp = total_fp = total_fn = 0
    per_type: dict[str, list[int]] = {}  # entity_type -> [tp, fp, fn]

    for sample in samples:
        res = deidentify_text(
            sample.text,
            mode=mode,
            secret=secret,
            tenant_id=tenant_id,
            redact_dates=redact_dates,
            custom_terms=custom_terms,
            extra_detectors=extra_detectors,
            min_confidence=min_confidence,
        )
        matched_gold: set[int] = set()
        matched_pred: set[int] = set()

        for p_idx, p_span in enumerate(res.spans):
            for g_idx, g_span in enumerate(sample.gold_spans):
                if g_idx in matched_gold:
                    continue
                if _spans_match(
                    p_span,
                    g_span,
                    match_mode=match_mode,
                    strict_entity_type=strict_entity_type,
                ):
                    matched_gold.add(g_idx)
                    matched_pred.add(p_idx)
                    total_tp += 1
                    bucket = per_type.setdefault(g_span.entity_type.upper(), [0, 0, 0])
                    bucket[0] += 1
                    break

        for p_idx, p_span in enumerate(res.spans):
            if p_idx not in matched_pred:
                total_fp += 1
                bucket = per_type.setdefault(p_span.entity_type.upper(), [0, 0, 0])
                bucket[1] += 1

        for g_idx, g_span in enumerate(sample.gold_spans):
            if g_idx not in matched_gold:
                total_fn += 1
                bucket = per_type.setdefault(g_span.entity_type.upper(), [0, 0, 0])
                bucket[2] += 1

    precision, recall, f1, f2 = _compute_prf(total_tp, total_fp, total_fn)
    by_entity: dict[str, EntityEvalMetrics] = {}
    for etype, (etp, efp, efn) in sorted(per_type.items()):
        ep, er, ef1, ef2 = _compute_prf(etp, efp, efn)
        by_entity[etype] = EntityEvalMetrics(
            entity_type=etype,
            tp=etp,
            fp=efp,
            fn=efn,
            precision=ep,
            recall=er,
            f1=ef1,
            f2=ef2,
        )

    body = {
        "sample_count": len(samples),
        "match_mode": match_mode,
        "tp": total_tp,
        "fp": total_fp,
        "fn": total_fn,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "f2": round(f2, 6),
        "by_entity": {k: v.to_dict() for k, v in by_entity.items()},
        "rules_version": TEXT_DEID_RULES_VERSION,
    }
    return TextDeidEvalReport(
        sample_count=len(samples),
        match_mode=match_mode,
        tp=total_tp,
        fp=total_fp,
        fn=total_fn,
        precision=precision,
        recall=recall,
        f1=f1,
        f2=f2,
        by_entity=by_entity,
        report_digest=canonical_digest(body),
    )


__all__ = [
    "DeidSpan",
    "DetectedSpan",
    "EntityEvalMetrics",
    "GoldPhiSample",
    "GoldPhiSpan",
    "PhiSpanDetector",
    "TEXT_DEID_RULES_VERSION",
    "TextDeidEvalReport",
    "TextDeidResult",
    "deidentify_text",
    "evaluate_text_deid",
    "is_valid_cn_id_card",
]
