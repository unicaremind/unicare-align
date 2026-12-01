from unicare_align import DataEngine, Pipeline, PipelineStage, Snapshot
from unicare_align.models import QualityReport


def test_processing_is_deterministic_and_replay_keyed():
    pipeline = Pipeline("p1", (PipelineStage("normalize", lambda value: {"value": value["value"] + 1}),))
    first = DataEngine().process(Snapshot("input://1", {"value": 1}), pipeline)
    second = DataEngine().process(Snapshot("input://1", {"value": 1}), pipeline)
    assert first == second
    assert first.status == "completed"
    assert first.output_ref == "input://1:normalize"


def test_quality_block_stops_processing():
    pipeline = Pipeline(
        "p1",
        (PipelineStage("check", lambda value: value, lambda _: QualityReport("BLOCK", 0.1, ("bad",))),),
    )
    result = DataEngine().process(Snapshot("input://2", {"ok": False}), pipeline)
    assert result.status == "blocked"
    assert result.stages[0].quality.status == "BLOCK"


def test_missing_provider_does_not_silently_fallback():
    def missing(_: object) -> object:
        raise RuntimeError("provider unavailable")

    result = DataEngine().process(
        Snapshot("input://3", {"value": 1}),
        Pipeline("p1", (PipelineStage("provider", missing),)),
    )
    assert result.status == "failed"
    assert "provider unavailable" in (result.error or "")

