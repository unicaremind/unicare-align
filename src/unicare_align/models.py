"""Versioned, serializable models owned by the portable engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
from typing import Any, Literal

Status = Literal["completed", "partial", "blocked", "failed"]


def canonical_digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    """Immutable input or output snapshot represented as JSON-compatible data."""

    ref: str
    data: Any
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.ref.strip():
            raise ValueError("snapshot ref is required")
        object.__setattr__(self, "digest", canonical_digest(self.data))


@dataclass(frozen=True)
class QualityReport:
    status: Literal["PASS", "WARN", "BLOCK"]
    score: float
    issues: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in {"PASS", "WARN", "BLOCK"}:
            raise ValueError("invalid quality status")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("quality score must be between 0 and 1")


@dataclass(frozen=True)
class StageResult:
    stage: str
    snapshot: Snapshot
    quality: QualityReport
    lineage: tuple[str, ...]


@dataclass(frozen=True)
class ProcessingResult:
    contract_version: str
    input_ref: str
    output_ref: str | None
    input_snapshot_digest: str
    schema_digest: str
    engine_version: str
    pipeline_version: str
    quality_report_ref: str | None
    lineage_ref: str | None
    rejected_records: tuple[Any, ...]
    replay_key: str
    status: Status
    stages: tuple[StageResult, ...] = ()
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"completed", "partial", "blocked", "failed"}:
            raise ValueError("invalid processing status")
        if not self.replay_key.strip():
            raise ValueError("replay_key is required")
        for name in ("input_snapshot_digest", "schema_digest"):
            value = getattr(self, name)
            if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
                raise ValueError(f"{name} must be a SHA-256 hex digest")
