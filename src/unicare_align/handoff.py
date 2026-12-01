"""Portable semantic handoff produced from a completed processing result."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from .models import ProcessingResult


@dataclass(frozen=True)
class SemanticHandoffPackage:
    """Reference-only handoff; authorization and durable audit stay in the host."""

    contract_version: str
    handoff_id: str
    tenant_id: str
    source_snapshot_ref: str
    source_snapshot_digest: str
    output_ref: str
    schema_digest: str
    quality_report_ref: str
    lineage_ref: str
    purpose: str
    processing_version: str
    metadata: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "contract_version", "handoff_id", "tenant_id", "source_snapshot_ref",
            "source_snapshot_digest", "output_ref", "schema_digest", "quality_report_ref",
            "lineage_ref", "purpose", "processing_version",
        ):
            if not str(getattr(self, name) or "").strip():
                raise ValueError(f"{name} is required")
        if len(self.source_snapshot_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.source_snapshot_digest
        ):
            raise ValueError("source_snapshot_digest must be a SHA-256 hex digest")


def build_semantic_handoff(
    result: ProcessingResult,
    *,
    tenant_id: str,
    handoff_id: str,
    purpose: str,
    schema_digest: str | None = None,
    metadata: Mapping[str, str] | None = None,
) -> SemanticHandoffPackage:
    """Build a handoff only from a successful or partial processing result."""
    if result.status not in {"completed", "partial"}:
        raise ValueError(f"processing result is not handoff-ready: {result.status}")
    if result.contract_version not in {"processing-result-0.2.0", "processing-result-0.3.0"}:
        raise ValueError("unsupported processing identity version")
    if (result.contract_version == "processing-result-0.3.0"
            and schema_digest is not None and schema_digest != result.schema_digest):
        raise ValueError("handoff schema_digest must match processing identity")
    if not result.output_ref or not result.quality_report_ref or not result.lineage_ref:
        raise ValueError("processing result lacks handoff references")
    return SemanticHandoffPackage(
        contract_version=("semantic-handoff-0.3.0"
                          if result.contract_version == "processing-result-0.3.0"
                          else "semantic-handoff-0.2.0"),
        handoff_id=handoff_id,
        tenant_id=tenant_id,
        source_snapshot_ref=result.input_ref,
        source_snapshot_digest=result.input_snapshot_digest,
        output_ref=result.output_ref,
        schema_digest=schema_digest or result.schema_digest,
        quality_report_ref=result.quality_report_ref,
        lineage_ref=result.lineage_ref,
        purpose=purpose,
        processing_version=result.pipeline_version,
        metadata=metadata or {},
    )
