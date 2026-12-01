import pytest

from unicare_align import (
    DataEngine,
    Pipeline,
    PipelineStage,
    SemanticHandoffPackage,
    Snapshot,
    build_semantic_handoff,
)


def _result(status_pipeline=None):
    pipeline = status_pipeline or Pipeline("p1", (PipelineStage("normalize", lambda value: value),))
    return DataEngine().process(Snapshot("input://1", {"value": 1}), pipeline)


def test_handoff_contains_references_only():
    result = _result()
    handoff = build_semantic_handoff(
        result,
        tenant_id="tenant-a",
        handoff_id="handoff-1",
        purpose="reasoning_context_input",
    )
    assert isinstance(handoff, SemanticHandoffPackage)
    assert handoff.source_snapshot_ref == "input://1"
    assert handoff.output_ref == "input://1:normalize"
    assert handoff.processing_version == "p1"


def test_blocked_processing_cannot_be_handoff():
    pipeline = Pipeline("p1", (PipelineStage("blocked", lambda value: (_ for _ in ()).throw(RuntimeError("no"))),))
    with pytest.raises(ValueError, match="not handoff-ready"):
        build_semantic_handoff(
            _result(pipeline), tenant_id="tenant-a", handoff_id="h", purpose="replay_support",
        )

