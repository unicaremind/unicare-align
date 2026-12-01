import pytest

from unicare_align import (
    DataEngine,
    Pipeline,
    PipelineStage,
    Snapshot,
    build_semantic_handoff,
    handoff_to_dict,
    processing_result_to_dict,
    validate_handoff_wire,
    validate_processing_result_wire,
)


def _contracts():
    result = DataEngine().process(Snapshot("input://1", {"value": 1}), Pipeline("p1", (PipelineStage("copy", lambda value: value),)))
    return processing_result_to_dict(result), handoff_to_dict(
        build_semantic_handoff(result, tenant_id="tenant-a", handoff_id="h1", purpose="replay_support")
    )


def test_wire_validators_accept_canonical_contracts():
    result, handoff = _contracts()
    validate_processing_result_wire(result)
    validate_handoff_wire(handoff)


def test_wire_validators_fail_closed_on_digest_and_nested_shape():
    result, handoff = _contracts()
    result["input_snapshot_digest"] = "bad"
    with pytest.raises(ValueError, match="input_snapshot_digest"):
        validate_processing_result_wire(result)
    handoff["metadata"] = []
    with pytest.raises(ValueError, match="metadata"):
        validate_handoff_wire(handoff)

