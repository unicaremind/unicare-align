from unicare_align import DataEngine, FieldSpec, Pipeline, PipelineStage, Snapshot


def test_pipeline_validation_stage_returns_partial_with_rejected_records():
    pipeline = Pipeline(
        "profile-v1",
        (PipelineStage(
            "validate",
            lambda rows: rows,
            validation_fields=(FieldSpec("id", type="string", required=True),),
        ),),
    )
    result = DataEngine().process(Snapshot("input://rows", [{"id": "ok"}, {"bad": True}]), pipeline)
    assert result.status == "partial"
    assert result.output_ref == "input://rows:validate"
    assert result.rejected_records[0]["index"] == 1
    assert result.rejected_records[0]["errors"] == ["id:required"]


def test_pipeline_validation_blocks_when_all_records_are_rejected():
    pipeline = Pipeline(
        "profile-v1",
        (PipelineStage(
            "validate",
            lambda rows: rows,
            validation_fields=(FieldSpec("id", type="string", required=True),),
        ),),
    )
    result = DataEngine().process(Snapshot("input://rows", [{"bad": True}]), pipeline)
    assert result.status == "blocked"
    assert result.output_ref == "input://rows:validate"
