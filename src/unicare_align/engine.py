"""Deterministic, side-effect-light processing engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

from .models import ProcessingResult, QualityReport, Snapshot, StageResult, canonical_digest
from .validation import FieldSpec, validate_records

Transform = Callable[[Any], Any]
QualityCheck = Callable[[Any], QualityReport]


@dataclass(frozen=True)
class PipelineStage:
    name: str
    transform: Transform
    quality_check: QualityCheck | None = None
    validation_fields: tuple[FieldSpec, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("stage name is required")


@dataclass(frozen=True)
class Pipeline:
    version: str
    stages: tuple[PipelineStage, ...]
    schema: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("pipeline version is required")


class DataEngine:
    """Execute a bounded pipeline without owning host governance or storage."""

    engine_version = "0.2.0"
    contract_version = "processing-result-0.3.0"

    def process(
        self,
        snapshot: Snapshot,
        pipeline: Pipeline,
        *,
        configuration: dict[str, Any] | None = None,
    ) -> ProcessingResult:
        config = configuration or {}
        # Bind the actual schema document and the ordered validation profiles.
        # Configuration is a separate replay input, not a schema identity.
        schema_digest = canonical_digest({
            "identity_version": "profile-schema-1",
            "schema": dict(pipeline.schema),
            "stages": [
                {"name": stage.name,
                 "validation_fields": [asdict(spec) for spec in stage.validation_fields]}
                for stage in pipeline.stages
            ],
        })
        replay_key = canonical_digest({
            "identity_version": "processing-replay-2",
            "contract_version": self.contract_version,
            "engine_version": self.engine_version,
            "input_snapshot_digest": snapshot.digest,
            "pipeline_version": pipeline.version,
            "schema_digest": schema_digest,
            "configuration_digest": canonical_digest(config),
        })
        current = snapshot
        lineage: list[str] = [snapshot.ref]
        stages: list[StageResult] = []
        rejected: list[Any] = []

        for stage in pipeline.stages:
            try:
                output = stage.transform(current.data)
                if stage.validation_fields:
                    validation = validate_records(output, stage.validation_fields)
                    output = list(validation.valid_records)
                    rejected.extend({
                        "index": item.index,
                        "record": item.record,
                        "errors": list(item.errors),
                    } for item in validation.rejected_records)
                next_snapshot = Snapshot(ref=f"{snapshot.ref}:{stage.name}", data=output)
                quality = stage.quality_check(output) if stage.quality_check else QualityReport("PASS", 1.0)
            except Exception as exc:
                return ProcessingResult(
                    contract_version=self.contract_version, input_ref=snapshot.ref, output_ref=None,
                    input_snapshot_digest=snapshot.digest, schema_digest=schema_digest,
                    engine_version=self.engine_version, pipeline_version=pipeline.version,
                    quality_report_ref=None, lineage_ref=None, rejected_records=tuple(rejected),
                    replay_key=replay_key, status="failed", stages=tuple(stages), error=str(exc),
                )
            lineage.append(next_snapshot.ref)
            stages.append(StageResult(stage.name, next_snapshot, quality, tuple(lineage)))
            current = next_snapshot
            if quality.status == "BLOCK":
                return ProcessingResult(
                    contract_version=self.contract_version, input_ref=snapshot.ref, output_ref=current.ref,
                    input_snapshot_digest=snapshot.digest, schema_digest=schema_digest,
                    engine_version=self.engine_version, pipeline_version=pipeline.version,
                    quality_report_ref=f"quality://{replay_key}", lineage_ref=f"lineage://{replay_key}",
                    rejected_records=tuple(rejected), replay_key=replay_key, status="blocked", stages=tuple(stages),
                )
            if rejected and not current.data:
                return ProcessingResult(
                    contract_version=self.contract_version, input_ref=snapshot.ref, output_ref=current.ref,
                    input_snapshot_digest=snapshot.digest, schema_digest=schema_digest,
                    engine_version=self.engine_version, pipeline_version=pipeline.version,
                    quality_report_ref=f"quality://{replay_key}", lineage_ref=f"lineage://{replay_key}",
                    rejected_records=tuple(rejected), replay_key=replay_key, status="blocked", stages=tuple(stages),
                )
            if rejected:
                return ProcessingResult(
                    contract_version=self.contract_version, input_ref=snapshot.ref, output_ref=current.ref,
                    input_snapshot_digest=snapshot.digest, schema_digest=schema_digest,
                    engine_version=self.engine_version, pipeline_version=pipeline.version,
                    quality_report_ref=f"quality://{replay_key}", lineage_ref=f"lineage://{replay_key}",
                    rejected_records=tuple(rejected), replay_key=replay_key, status="partial", stages=tuple(stages),
                )

        status = "partial" if any(s.quality.status == "WARN" for s in stages) else "completed"
        return ProcessingResult(
            contract_version=self.contract_version, input_ref=snapshot.ref, output_ref=current.ref,
            input_snapshot_digest=snapshot.digest, schema_digest=schema_digest,
            engine_version=self.engine_version, pipeline_version=pipeline.version,
            quality_report_ref=f"quality://{replay_key}", lineage_ref=f"lineage://{replay_key}",
            rejected_records=tuple(rejected), replay_key=replay_key, status=status, stages=tuple(stages),
        )
