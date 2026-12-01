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


DATASET_MANIFEST_REQUIRED = {
    "contract_version", "dataset_id", "dataset_version", "record_count",
    "content_digest", "source_snapshot_refs", "pipeline_version",
    "deid_policy_ref", "rules_versions", "cohort_summary",
    "split_summary", "metadata", "manifest_digest",
}
DRIFT_REPORT_REQUIRED = {
    "status", "baseline_profile_id", "baseline_digest",
    "observed_row_count", "columns", "rules_version",
}
LAB_UNIT_RECEIPT_REQUIRED = {
    "value", "unit", "original_value", "original_unit",
    "canonical_from_unit", "dimension", "method",
    "source_authority", "rounding_mode", "rules_version", "receipt_digest",
}
LAB_UNIT_RECEIPT_OPTIONAL = {
    "factor", "offset", "analyte_code", "used_molar_mass",
    "table_id", "table_version", "table_digest", "decimal_places",
}
LINKAGE_REPORT_REQUIRED = {
    "record_count", "candidate_pairs_evaluated", "match_count",
    "clerical_review_count", "cluster_count", "matches",
    "clerical_reviews", "clusters", "record_to_cluster",
    "report_digest", "rules_version",
}


def validate_dataset_manifest_wire(value: Mapping[str, Any]) -> None:
    _validate_object(value, DATASET_MANIFEST_REQUIRED, "dataset manifest")
    _validate_json(dict(value))
    if value["contract_version"] != "dataset-manifest-0.1.0":
        raise ValueError("dataset manifest contract_version must be dataset-manifest-0.1.0")
    for field in ("dataset_id", "dataset_version", "pipeline_version"):
        _validate_string(value[field], field, nonempty=True)
    if type(value["record_count"]) is not int or value["record_count"] < 0:
        raise ValueError("record_count must be a non-negative integer")
    _validate_digest(value["content_digest"], "content_digest")
    _validate_digest(value["manifest_digest"], "manifest_digest")
    _validate_strings(value["source_snapshot_refs"], "source_snapshot_refs")
    if not value["source_snapshot_refs"]:
        raise ValueError("source_snapshot_refs must be non-empty")
    if value["deid_policy_ref"] is not None:
        _validate_string(value["deid_policy_ref"], "deid_policy_ref")
    if not isinstance(value["rules_versions"], dict) or not isinstance(value["metadata"], dict):
        raise ValueError("rules_versions and metadata must be objects")


def validate_drift_report_wire(value: Mapping[str, Any]) -> None:
    _validate_object(value, DRIFT_REPORT_REQUIRED, "drift report")
    _validate_json(dict(value))
    if value["status"] not in ("OK", "WARN", "ALERT"):
        raise ValueError("drift report status must be OK, WARN, or ALERT")
    _validate_string(value["baseline_profile_id"], "baseline_profile_id", nonempty=True)
    _validate_digest(value["baseline_digest"], "baseline_digest")
    if type(value["observed_row_count"]) is not int or value["observed_row_count"] < 0:
        raise ValueError("observed_row_count must be a non-negative integer")
    _validate_string(value["rules_version"], "rules_version", nonempty=True)
    if not isinstance(value["columns"], list):
        raise ValueError("columns must be an array")


def validate_lab_unit_receipt_wire(value: Mapping[str, Any]) -> None:
    if not isinstance(value, Mapping):
        raise ValueError("lab unit receipt must be an object")
    missing = sorted(LAB_UNIT_RECEIPT_REQUIRED - set(value))
    if missing:
        raise ValueError(f"lab unit receipt missing fields: {', '.join(missing)}")
    extra = sorted(set(value) - (LAB_UNIT_RECEIPT_REQUIRED | LAB_UNIT_RECEIPT_OPTIONAL))
    if extra:
        raise ValueError(f"lab unit receipt has unexpected fields: {', '.join(extra)}")
    _validate_json(dict(value))
    for field in ("value", "unit", "original_value", "original_unit", "canonical_from_unit", "dimension", "source_authority", "rules_version"):
        _validate_string(value[field], field, nonempty=True)
    if value["method"] not in (
        "identity", "dimensional_linear", "temperature_affine",
        "stoichiometric_molar_mass", "custom_rule_forward", "custom_rule_inverse",
    ):
        raise ValueError("invalid lab unit receipt method")
    if value["rounding_mode"] not in ("ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_UP", "ROUND_DOWN"):
        raise ValueError("invalid lab unit receipt rounding_mode")
    _validate_digest(value["receipt_digest"], "receipt_digest")
    if "table_digest" in value:
        _validate_digest(value["table_digest"], "table_digest")


def validate_linkage_report_wire(value: Mapping[str, Any]) -> None:
    if not isinstance(value, Mapping):
        raise ValueError("linkage report must be an object")
    missing = sorted(LINKAGE_REPORT_REQUIRED - set(value))
    if missing:
        raise ValueError(f"linkage report missing fields: {', '.join(missing)}")
    extra = sorted(set(value) - (LINKAGE_REPORT_REQUIRED | {"skipped_blocks"}))
    if extra:
        raise ValueError(f"linkage report has unexpected fields: {', '.join(extra)}")
    _validate_json(dict(value))
    for field in ("record_count", "candidate_pairs_evaluated", "match_count", "clerical_review_count", "cluster_count"):
        if type(value[field]) is not int or value[field] < 0:
            raise ValueError(f"{field} must be a non-negative integer")
    for field in ("matches", "clerical_reviews", "clusters"):
        if not isinstance(value[field], list):
            raise ValueError(f"{field} must be an array")
    if not isinstance(value["record_to_cluster"], dict):
        raise ValueError("record_to_cluster must be an object")
    _validate_digest(value["report_digest"], "report_digest")
    _validate_string(value["rules_version"], "rules_version", nonempty=True)


WIRE_VALIDATORS = {
    "processing-result": validate_processing_result_wire,
    "semantic-handoff": validate_handoff_wire,
    "batch-standardization": validate_batch_standardization_wire,
    "dataset-manifest": validate_dataset_manifest_wire,
    "drift-report": validate_drift_report_wire,
    "lab-unit-receipt": validate_lab_unit_receipt_wire,
    "linkage-report": validate_linkage_report_wire,
}


def validate_wire_payload(contract_name: str, value: Mapping[str, Any]) -> None:
    """Validate a serialized JSON wire payload against a named contract."""
    validator = WIRE_VALIDATORS.get(contract_name)
    if validator is None:
        supported = ", ".join(sorted(WIRE_VALIDATORS))
        raise ValueError(f"unsupported wire contract {contract_name!r} (known: {supported})")
    validator(value)
