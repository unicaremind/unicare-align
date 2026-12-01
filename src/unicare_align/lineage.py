"""Deterministic lineage-to-field mapping suggestions.

This module intentionally does not read a glossary, persist mappings, or
confirm clinical terminology. Callers supply small portable views and the
host decides whether a human may approve a suggestion.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional, Sequence

LINEAGE_RULES_VERSION = "lineage-suggestion-0.1.0"
_SOURCE = "auto:field_lineage"


def _normalize(value: str) -> str:
    return re.sub(r"[_\-\s、。，]+", " ", value).strip().lower()


def _confidence(term_key: str, field: str) -> Optional[float]:
    term = _normalize(term_key)
    target = _normalize(field)
    if not term or not target:
        return None
    if term == target:
        return 1.0
    if term in target or target in term:
        return 0.8
    if set(term.split()) & set(target.split()):
        return 0.5
    return None


@dataclass(frozen=True)
class FieldLineageRow:
    canonical_table: str
    canonical_field: str


@dataclass(frozen=True)
class TermRow:
    term_id: str
    term_name: str


@dataclass(frozen=True)
class MappingSuggestion:
    term_id: str
    table_name: str
    column_name: str
    confidence: float
    source: str = _SOURCE
    is_confirmed: bool = False


class LineageSuggestionService:
    """Derive candidates; persistence and human confirmation remain external."""

    def derive(
        self,
        terms: Sequence[TermRow],
        lineage_rows: Sequence[FieldLineageRow],
    ) -> list[MappingSuggestion]:
        if not terms or not lineage_rows:
            return []
        suggestions: list[MappingSuggestion] = []
        for row in lineage_rows:
            for term in terms:
                confidence = max(
                    (score for key in (term.term_id, term.term_name)
                     if (score := _confidence(key, row.canonical_field)) is not None),
                    default=0.0,
                )
                if confidence >= 0.5:
                    suggestions.append(MappingSuggestion(
                        term.term_id, row.canonical_table, row.canonical_field, confidence,
                    ))
        return sorted(
            suggestions,
            key=lambda item: (-item.confidence, item.table_name, item.column_name, item.term_id),
        )

