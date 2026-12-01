from unicare_align import FieldSpec, standardize_batch


def test_batch_standardization_returns_digests_and_rejections():
    result = standardize_batch(
        [
            {"id": "a", "date": "03/17/2026", "weight": 10, "weight_unit": "lbs"},
            {"date": "not-valid"},
        ],
        profile=(FieldSpec("id", type="string", required=True),),
    )
    assert result.status == "partial"
    assert result.records == ({
        "id": "a", "date": "2026-03-17T00:00:00Z", "weight": 4.53592, "weight_unit": "kg",
    },)
    assert result.rejected_records[0].index == 1
    assert result.input_digest != result.output_digest


def test_batch_with_all_rejected_rows_is_blocked():
    result = standardize_batch([{"bad": True}], profile=(FieldSpec("id", required=True),))
    assert result.status == "blocked"
    assert result.records == ()

