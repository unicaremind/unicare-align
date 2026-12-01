from unicare_align import FieldSpec, validate_records
import pytest


def test_validation_preserves_valid_and_structured_rejected_records():
    report = validate_records(
        [
            {"id": "a", "age": 10, "code": "A1"},
            {"id": "b", "age": 200, "code": "bad"},
            {"age": 20, "code": "B2"},
        ],
        [
            FieldSpec("id", type="string", required=True),
            FieldSpec("age", type="integer", minimum=0, maximum=120),
            FieldSpec("code", type="string", pattern=r"[A-Z][0-9]"),
        ],
    )
    assert len(report.valid_records) == 1
    assert [item.index for item in report.rejected_records] == [1, 2]
    assert report.rejected_records[0].errors == ("age:maximum", "code:pattern")
    assert report.rejected_records[1].errors == ("id:required",)
    assert report.profile_digest


def test_validation_is_deterministic_and_does_not_silently_drop_bad_rows():
    fields = [FieldSpec("value", type="number", enum=(1, 2, 3))]
    first = validate_records([{"value": "1"}, {"value": 2}], fields)
    second = validate_records([{"value": "1"}, {"value": 2}], fields)
    assert first == second
    assert len(first.rejected_records) == 1
    assert first.rejected_records[0].record == {"value": "1"}


def test_invalid_profile_is_configuration_error():
    with pytest.raises(ValueError, match="unsupported field type"):
        FieldSpec("value", type="clinical_code")
    with pytest.raises(ValueError, match="minimum must not exceed maximum"):
        FieldSpec("value", minimum=10, maximum=1)


def test_any_type_still_checks_declared_enum():
    result = validate_records([{"code": "other"}], [FieldSpec("code", enum=("approved",))])
    assert result.rejected_records[0].errors == ("code:enum",)
