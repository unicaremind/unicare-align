"""Section-aware, deterministic clinical text chunking with provenance anchors.

Designed for clinical RAG and longitudinal EHR indexing where naive fixed-length
character slicing breaks lab value+unit pairs or clinical negation phrases:

* Recognizes bilingual (Chinese & English) clinical note headings (主诉 / Chief
  Complaint, 现病史 / HPI, 既往史 / PMH, 过敏史 / Allergies, 体格检查 /
  Physical Exam, 辅助检查 / Labs, 诊断 / Diagnosis, 诊疗经过 / Hospital Course,
  出院医嘱 / Plan / Medications).
* Splits long sections on sentence/line boundaries with configurable
  ``max_chars`` and ``overlap_chars``.
* Attaches content-addressed ``chunk_id``, ``source_record_id``, ``section_type``,
  exact ``char_start``/``char_end`` offsets, and ``chunk_digest`` to every chunk.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any

from .models import canonical_digest

CHUNKING_RULES_VERSION = "clinical-chunking-0.1.0"

# Ordered heading patterns -> canonical section_type
_SECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("chief_complaint", re.compile(r"^(?:主诉|Chief\s+Complaint)\s*[:：]?\s*", re.IGNORECASE)),
    ("hpi", re.compile(r"^(?:现病史|History\s+of\s+Present\s+Illness|HPI)\s*[:：]?\s*", re.IGNORECASE)),
    ("pmh", re.compile(r"^(?:既往史|Past\s+Medical\s+History|PMH)\s*[:：]?\s*", re.IGNORECASE)),
    ("allergies", re.compile(r"^(?:过敏史|Allergies)\s*[:：]?\s*", re.IGNORECASE)),
    ("physical_exam", re.compile(r"^(?:体格检查|查体|Physical\s+Exam(?:ination)?)\s*[:：]?\s*", re.IGNORECASE)),
    ("labs_imaging", re.compile(r"^(?:辅助检查|实验室检查|检验结果|影像检查|Labs?|Imaging|Diagnostic\s+Results?)\s*[:：]?\s*", re.IGNORECASE)),
    ("diagnosis", re.compile(r"^(?:初步诊断|出院诊断|入院诊断|临床诊断|诊断|Assessment|Diagnosis|Diagnoses)\s*[:：]?\s*", re.IGNORECASE)),
    ("hospital_course", re.compile(r"^(?:诊疗经过|住院经过|Hospital\s+Course)\s*[:：]?\s*", re.IGNORECASE)),
    ("plan_medications", re.compile(r"^(?:出院医嘱|出院带药|治疗方案|用药医嘱|Plan|Medications?|Discharge\s+Instructions?)\s*[:：]?\s*", re.IGNORECASE)),
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；\n])|(?<=[.!?;])\s+")


@dataclass(frozen=True)
class ClinicalChunk:
    """Single provenance-anchored chunk of a clinical note."""

    chunk_id: str
    source_record_id: str
    chunk_index: int
    section_type: str
    section_heading: str
    text: str
    char_start: int
    char_end: int
    chunk_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "source_record_id": self.source_record_id,
            "chunk_index": self.chunk_index,
            "section_type": self.section_type,
            "section_heading": self.section_heading,
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "chunk_digest": self.chunk_digest,
        }


@dataclass(frozen=True)
class ChunkingResult:
    """Deterministic collection of chunks for one clinical document."""

    source_record_id: str
    chunks: tuple[ClinicalChunk, ...]
    source_digest: str
    result_digest: str
    rules_version: str = CHUNKING_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_record_id": self.source_record_id,
            "chunk_count": len(self.chunks),
            "chunks": [c.to_dict() for c in self.chunks],
            "source_digest": self.source_digest,
            "result_digest": self.result_digest,
            "rules_version": self.rules_version,
        }


def _detect_heading(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped:
        return None
    for sec_type, pattern in _SECTION_PATTERNS:
        m = pattern.match(stripped)
        if m:
            return sec_type, m.group(0).strip().rstrip(":：")
    return None


def _split_sections(text: str) -> list[tuple[str, str, int, int]]:
    """Split text into ``(section_type, heading, start, end)`` spans."""
    lines_with_offsets: list[tuple[str, int, int]] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        lines_with_offsets.append((line, pos, pos + len(line)))
        pos += len(line)
    if not lines_with_offsets:
        return []

    sections: list[tuple[str, str, int, int]] = []
    cur_type = "general"
    cur_heading = ""
    cur_start = 0

    for line, lstart, lend in lines_with_offsets:
        detected = _detect_heading(line)
        if detected is not None:
            if lstart > cur_start and text[cur_start:lstart].strip():
                sections.append((cur_type, cur_heading, cur_start, lstart))
            cur_type, cur_heading = detected
            cur_start = lstart
    if len(text) > cur_start and text[cur_start:].strip():
        sections.append((cur_type, cur_heading, cur_start, len(text)))
    return sections


def _split_sentences_with_offsets(segment: str, base_offset: int) -> list[tuple[str, int, int]]:
    parts: list[tuple[str, int, int]] = []
    cursor = 0
    for m in _SENTENCE_SPLIT_RE.finditer(segment):
        end = m.end()
        piece = segment[cursor:end]
        if piece.strip():
            parts.append((piece, base_offset + cursor, base_offset + end))
        cursor = end
    if cursor < len(segment):
        tail = segment[cursor:]
        if tail.strip():
            parts.append((tail, base_offset + cursor, base_offset + len(segment)))
    return parts


def chunk_clinical_text(
    text: str,
    *,
    source_record_id: str,
    max_chars: int = 512,
    overlap_chars: int = 64,
) -> ChunkingResult:
    """Split clinical note text into section-aware, provenance-anchored chunks."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if not isinstance(source_record_id, str) or not source_record_id.strip():
        raise ValueError("source_record_id is required")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 32:
        raise ValueError("max_chars must be an integer >= 32")
    if isinstance(overlap_chars, bool) or not isinstance(overlap_chars, int) or not (0 <= overlap_chars < max_chars):
        raise ValueError("overlap_chars must satisfy 0 <= overlap_chars < max_chars")

    rid = source_record_id.strip()
    source_digest = sha256(text.encode("utf-8")).hexdigest()
    sections = _split_sections(text)

    chunks: list[ClinicalChunk] = []
    for sec_type, sec_heading, sec_start, sec_end in sections:
        segment = text[sec_start:sec_end]
        if len(segment.strip()) <= max_chars:
            raw_spans = [(segment.strip(), sec_start, sec_end)]
        else:
            sentences = _split_sentences_with_offsets(segment, sec_start)
            raw_spans = []
            buf: list[tuple[str, int, int]] = []
            buf_len = 0
            for sent_text, s_start, s_end in sentences:
                if buf and buf_len + len(sent_text) > max_chars:
                    chunk_text = "".join(p[0] for p in buf).strip()
                    raw_spans.append((chunk_text, buf[0][1], buf[-1][2]))
                    # Keep trailing sentences up to overlap_chars
                    overlap_buf: list[tuple[str, int, int]] = []
                    ov_len = 0
                    for item in reversed(buf):
                        if ov_len + len(item[0]) <= overlap_chars:
                            overlap_buf.insert(0, item)
                            ov_len += len(item[0])
                        else:
                            break
                    buf = overlap_buf
                    buf_len = ov_len
                buf.append((sent_text, s_start, s_end))
                buf_len += len(sent_text)
            if buf:
                chunk_text = "".join(p[0] for p in buf).strip()
                raw_spans.append((chunk_text, buf[0][1], buf[-1][2]))

        for chunk_text, c_start, c_end in raw_spans:
            if not chunk_text:
                continue
            idx = len(chunks)
            c_digest = canonical_digest({
                "source_record_id": rid,
                "section_type": sec_type,
                "char_start": c_start,
                "char_end": c_end,
                "text": chunk_text,
            })
            chunks.append(
                ClinicalChunk(
                    chunk_id=f"chk-{c_digest[:16]}",
                    source_record_id=rid,
                    chunk_index=idx,
                    section_type=sec_type,
                    section_heading=sec_heading,
                    text=chunk_text,
                    char_start=c_start,
                    char_end=c_end,
                    chunk_digest=c_digest,
                )
            )

    result_digest = canonical_digest({
        "rules_version": CHUNKING_RULES_VERSION,
        "source_record_id": rid,
        "source_digest": source_digest,
        "chunk_digests": [c.chunk_digest for c in chunks],
    })
    return ChunkingResult(
        source_record_id=rid,
        chunks=tuple(chunks),
        source_digest=source_digest,
        result_digest=result_digest,
    )


__all__ = [
    "CHUNKING_RULES_VERSION",
    "ChunkingResult",
    "ClinicalChunk",
    "chunk_clinical_text",
]
