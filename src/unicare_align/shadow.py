"""Non-invasive dual-run comparison for migration windows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .models import canonical_digest


@dataclass(frozen=True)
class ShadowRunReport:
    input_digest: str
    legacy_digest: str
    candidate_digest: str
    equivalent: bool
    differences: tuple[str, ...] = ()


def compare_outputs(
    input_snapshot: Any,
    legacy: Callable[[Any], Any],
    candidate: Callable[[Any], Any],
) -> ShadowRunReport:
    """Compare canonical output bytes without selecting a winner."""
    legacy_output = legacy(input_snapshot)
    candidate_output = candidate(input_snapshot)
    legacy_digest = canonical_digest(legacy_output)
    candidate_digest = canonical_digest(candidate_output)
    differences: tuple[str, ...] = () if legacy_digest == candidate_digest else (
        "canonical_output_digest_mismatch",
    )
    return ShadowRunReport(
        input_digest=canonical_digest(input_snapshot),
        legacy_digest=legacy_digest,
        candidate_digest=candidate_digest,
        equivalent=not differences,
        differences=differences,
    )

