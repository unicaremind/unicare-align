"""Stable JSON wire helpers for portable engine contracts."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping

from .handoff import SemanticHandoffPackage
from .models import ProcessingResult, QualityReport, Snapshot, StageResult, canonical_digest
from .validation import RecordRejection
from .standardization import BatchStandardizationResult

PROCESSING_REQUIRED = {
    "contract_version", "input_ref", "output_ref", "input_snapshot_digest",
    "schema_digest", "engine_version", "pipeline_version", "quality_report_ref",
    "lineage_ref", "rejected_records", "replay_key", "status", "error", "stages",
}
HANDOFF_REQUIRED = {
    "contract_version", "handoff_id", "tenant_id", "source_snapshot_ref",
    "source_snapshot_digest", "output_ref", "schema_digest", "quality_report_ref",
    "lineage_ref", "purpose", "processing_version", "metadata",
}
BATCH_REQUIRED = {"contract_version", "records", "rejected_records", "input_digest", "output_digest", "rules_version", "status"}


def _require_supported(value: str, prefix: str) -> None:
    match = re.fullmatch(re.escape(prefix) + r"-(\d+)\.(\d+)\.(\d+)", value)
    if not match or int(match.group(1)) != 0:
        raise ValueError(f"unsupported contract version: {value}")


def validate_processing_result_wire(value: Mapping[str, Any]) -> None:
    _validate_object(value, PROCESSING_REQUIRED, "processing result")
    _validate_json(dict(value))
    _require_supported_version(value["contract_version"], "processing-result")
    for name in ("input_ref", "engine_version", "pipeline_version", "replay_key"):
        _validate_string(value[name], name, nonempty=True)
    for name in ("output_ref", "quality_report_ref", "lineage_ref", "error"):
        if value[name] is not None:
            _validate_string(value[name], name)
    _validate_digest(value["input_snapshot_digest"], "input_snapshot_digest")
    _validate_digest(value["schema_digest"], "schema_digest")
    if value["status"] not in ("completed", "partial", "blocked", "failed"):
        raise ValueError("invalid processing result status")
    if not isinstance(value["stages"], list) or not isinstance(value["rejected_records"], list):
        raise ValueError("stages and rejected_records must be arrays")
    for stage in value["stages"]:
        _validate_object(stage, {"stage", "snapshot", "quality", "lineage"}, "stage")
        _validate_string(stage["stage"], "stage name", nonempty=True)
        _validate_object(stage["snapshot"], {"ref", "data"}, "stage snapshot")
        _validate_string(stage["snapshot"]["ref"], "snapshot ref", nonempty=True)
        quality = stage["quality"]
        _validate_object(quality, {"status", "score", "issues"}, "stage quality")
        if quality["status"] not in ("PASS", "WARN", "BLOCK"):
            raise ValueError("invalid stage quality status")
        score = quality["score"]
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("stage quality score must be a number between 0 and 1")
        _validate_strings(quality["issues"], "quality issues")
        _validate_strings(stage["lineage"], "stage lineage")


def validate_handoff_wire(value: Mapping[str, Any]) -> None:
    _validate_object(value, HANDOFF_REQUIRED, "semantic handoff")
    _validate_json(dict(value))
    _require_supported_version(value["contract_version"], "semantic-handoff")
    for name in HANDOFF_REQUIRED - {"metadata", "contract_version"}:
        _validate_string(value[name], name, nonempty=True)
    _validate_digest(value["source_snapshot_digest"], "source_snapshot_digest")
    if value["contract_version"] == "semantic-handoff-0.3.0":
        _validate_digest(value["schema_digest"], "schema_digest")
    if not isinstance(value["metadata"], dict):
        raise ValueError("handoff metadata must be an object")
    for item in value["metadata"].values():
        _validate_string(item, "metadata value")


def _require_supported_version(value: Any, prefix: str) -> None:
    _validate_string(value, "contract_version", nonempty=True)
    _require_supported(value, prefix)
    if value not in {f"{prefix}-0.2.0", f"{prefix}-0.3.0"}:
        raise ValueError("unsupported contract version")


def _validate_string(value: Any, label: str, *, nonempty: bool = False) -> None:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ValueError(f"{label} must be a {'non-empty ' if nonempty else ''}string")


def _validate_strings(value: Any, label: str) -> None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be a string array")


def _validate_json(value: Any) -> None:
    """Reject Python-only values, nonfinite numbers, cycles and nonstring keys."""
    active: set[int] = set()

    def visit(item: Any) -> None:
        if isinstance(item, (dict, list)):
            identity = id(item)
            if identity in active:
                raise ValueError("cyclic JSON value")
            active.add(identity)
            if isinstance(item, dict):
                if not all(isinstance(key, str) for key in item):
                    raise ValueError("JSON object keys must be strings")
                children = item.values()
            else:
                children = item
            for child in children:
                visit(child)
            active.remove(identity)
        elif type(item) is float:
            if not math.isfinite(item):
                raise ValueError("JSON numbers must be finite")
        elif item is not None and type(item) not in (str, int, bool):
            raise ValueError("payload must contain JSON values")

    try:
        visit(value)
        json.dumps(value, allow_nan=False)
    except (TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("payload must contain serializable JSON values") from exc


def batch_standardization_to_dict(result: BatchStandardizationResult) -> dict[str, Any]:
    value = {
        "contract_version": "batch-standardization-0.1.0",
        "records": list(result.records),
        "rejected_records": [
            {"index": item.index, "record": item.record, "errors": list(item.errors)}
            for item in result.rejected_records
        ],
        "input_digest": result.input_digest,
        "output_digest": result.output_digest,
        "rules_version": result.rules_version,
        "status": result.status,
    }

    validate_batch_standardization_wire(value)
    return value


def batch_standardization_from_dict(value: Mapping[str, Any]) -> BatchStandardizationResult:
    validate_batch_standardization_wire(value)
    return BatchStandardizationResult(
        records=tuple(dict(record) for record in value["records"]),
        rejected_records=tuple(
            RecordRejection(item["index"], item["record"], tuple(item["errors"]))
            for item in value["rejected_records"]
        ),
        input_digest=value["input_digest"],
        output_digest=value["output_digest"],
        rules_version=value["rules_version"],
    )


def validate_batch_standardization_wire(value: Mapping[str, Any]) -> None:
    _validate_object(value, BATCH_REQUIRED, "batch standardization")
    if set(value) != BATCH_REQUIRED:
        raise ValueError("unexpected batch standardization fields")
    if value["contract_version"] != "batch-standardization-0.1.0":
        raise ValueError("batch standardization contract must be 0.1.0")
    for field in ("input_digest", "output_digest"):
        _validate_digest(value[field], field)
    if not isinstance(value["rules_version"], str) or not value["rules_version"].strip():
        raise ValueError("rules_version must be a non-empty string")
    if not isinstance(value["records"], list) or not isinstance(value["rejected_records"], list):
        raise ValueError("records and rejected_records must be arrays")
    if not all(isinstance(record, dict) for record in value["records"]):
        raise ValueError("records must contain objects")
    indices = set()
    total = len(value["records"]) + len(value["rejected_records"])
    for item in value["rejected_records"]:
        _validate_object(item, {"index", "record", "errors"}, "rejected record")
        if set(item) != {"index", "record", "errors"}:
            raise ValueError("unexpected rejected record fields")
        index = item["index"]
        if type(index) is not int or not 0 <= index < total or index in indices:
            raise ValueError("rejected record index must be unique and within input bounds")
        indices.add(index)
        if (not isinstance(item["errors"], list) or not item["errors"]
                or not all(isinstance(error, str) and error.strip() for error in item["errors"])):
            raise ValueError("rejected record errors must be a non-empty string array")
    expected = ("partial" if value["records"] else "blocked") if indices else "completed"
    if value["status"] != expected:
        raise ValueError("batch status does not match records and rejected_records")
    _validate_json(dict(value))
    if canonical_digest(value["records"]) != value["output_digest"]:
        raise ValueError("output_digest does not match records")


def _validate_object(value: Mapping[str, Any], required: set[str], label: str) -> None:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be an object")
    if not all(isinstance(key, str) for key in value):
        raise ValueError(f"{label} keys must be strings")
    if set(value) - required:
        raise ValueError(f"{label} has unexpected fields")
    missing = sorted(required - set(value))
    if missing:
        raise ValueError(f"{label} missing fields: {', '.join(missing)}")


def _validate_digest(value: Any, field: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{field} must be a SHA-256 hex digest")


def processing_result_to_dict(result: ProcessingResult) -> dict[str, Any]:
    value = {
        "contract_version": result.contract_version,
        "input_ref": result.input_ref,
        "output_ref": result.output_ref,
        "input_snapshot_digest": result.input_snapshot_digest,
        "schema_digest": result.schema_digest,
        "engine_version": result.engine_version,
        "pipeline_version": result.pipeline_version,
        "quality_report_ref": result.quality_report_ref,
        "lineage_ref": result.lineage_ref,
        "rejected_records": list(result.rejected_records),
        "replay_key": result.replay_key,
        "status": result.status,
        "error": result.error,
        "stages": [
            {
                "stage": stage.stage,
                "snapshot": {"ref": stage.snapshot.ref, "data": stage.snapshot.data},
                "quality": {
                    "status": stage.quality.status,
                    "score": stage.quality.score,
                    "issues": list(stage.quality.issues),
                },
                "lineage": list(stage.lineage),
            }
            for stage in result.stages
        ],
    }

    validate_processing_result_wire(value)
    return value


def processing_result_from_dict(value: Mapping[str, Any]) -> ProcessingResult:
    validate_processing_result_wire(value)
    contract_version = value["contract_version"]
    _require_supported(contract_version, "processing-result")
    stages = tuple(
        StageResult(
            stage=item["stage"],
            snapshot=Snapshot(item["snapshot"]["ref"], item["snapshot"]["data"]),
            quality=QualityReport(
                item["quality"]["status"],
                item["quality"]["score"],
                tuple(item["quality"]["issues"]),
            ),
            lineage=tuple(item["lineage"]),
        )
        for item in value.get("stages", [])
    )
    return ProcessingResult(
        contract_version=contract_version,
        input_ref=value["input_ref"],
        output_ref=value.get("output_ref"),
        input_snapshot_digest=value["input_snapshot_digest"],
        schema_digest=value["schema_digest"],
        engine_version=value["engine_version"],
        pipeline_version=value["pipeline_version"],
        quality_report_ref=value.get("quality_report_ref"),
        lineage_ref=value.get("lineage_ref"),
        rejected_records=tuple(value.get("rejected_records", [])),
        replay_key=value["replay_key"],
        status=value["status"],
        stages=stages,
        error=value.get("error"),
    )


def handoff_to_dict(handoff: SemanticHandoffPackage) -> dict[str, Any]:
    value = {**handoff.__dict__, "metadata": dict(handoff.metadata)}
    validate_handoff_wire(value)
    return value


def handoff_from_dict(value: Mapping[str, Any]) -> SemanticHandoffPackage:
    validate_handoff_wire(value)
    contract_version = value["contract_version"]
    _require_supported(contract_version, "semantic-handoff")
    return SemanticHandoffPackage(
        contract_version=contract_version,
        handoff_id=value["handoff_id"],
        tenant_id=value["tenant_id"],
        source_snapshot_ref=value["source_snapshot_ref"],
        source_snapshot_digest=value["source_snapshot_digest"],
        output_ref=value["output_ref"],
        schema_digest=value["schema_digest"],
        quality_report_ref=value["quality_report_ref"],
        lineage_ref=value["lineage_ref"],
        purpose=value["purpose"],
        processing_version=value["processing_version"],
        metadata=dict(value["metadata"]),
    )


def canonical_json(value: Mapping[str, Any]) -> str:
    _validate_json(dict(value))
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
