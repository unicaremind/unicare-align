import pytest

from unicare_align import (
    DataEngine,
    Pipeline,
    PipelineStage,
    Snapshot,
    build_semantic_handoff,
    canonical_json,
    handoff_from_dict,
    handoff_to_dict,
    processing_result_from_dict,
    processing_result_to_dict,
)


def test_processing_result_json_round_trip_is_canonical():
    result = DataEngine().process(
        Snapshot("input://1", {"value": 1}),
        Pipeline("p1", (PipelineStage("copy", lambda value: value),)),
    )
    encoded = processing_result_to_dict(result)
    assert processing_result_from_dict(encoded) == result
    assert canonical_json(encoded) == canonical_json(processing_result_to_dict(processing_result_from_dict(encoded)))


def test_handoff_json_round_trip_and_major_version_rejection():
    result = DataEngine().process(
        Snapshot("input://1", {"value": 1}),
        Pipeline("p1", (PipelineStage("copy", lambda value: value),)),
    )
    handoff = build_semantic_handoff(result, tenant_id="tenant-a", handoff_id="h1", purpose="replay_support")
    assert handoff_from_dict(handoff_to_dict(handoff)) == handoff
    invalid = {**handoff_to_dict(handoff), "contract_version": "semantic-handoff-1.0.0"}
    with pytest.raises(ValueError, match="unsupported contract version"):
        handoff_from_dict(invalid)


def test_top_level_exports_canonical_digest_and_version_metadata():
    import unicare_align

    digest = unicare_align.canonical_digest({"b": 2, "a": 1})
    assert digest == unicare_align.canonical_digest({"a": 1, "b": 2})
    assert len(digest) == 64
    assert isinstance(unicare_align.__version__, str) and unicare_align.__version__.strip()
    assert unicare_align.BATCH_RULES_VERSIONS["iso8601-v2"] == "format-units-0.2.0"
    assert set(unicare_align.FORMAT_PROFILES) == set(unicare_align.BATCH_RULES_VERSIONS)
