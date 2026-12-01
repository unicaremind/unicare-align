from unicare_align import ShadowRunReport, compare_outputs


def test_shadow_run_reports_equivalence_without_selecting_a_result():
    report = compare_outputs({"x": 1}, lambda value: {"x": value["x"] + 1}, lambda value: {"x": 2})
    assert isinstance(report, ShadowRunReport)
    assert report.equivalent is True
    assert report.legacy_digest == report.candidate_digest


def test_shadow_run_records_differences():
    report = compare_outputs({"x": 1}, lambda value: {"x": value["x"]}, lambda value: {"x": value["x"] + 1})
    assert report.equivalent is False
    assert report.differences == ("canonical_output_digest_mismatch",)
    assert report.input_digest

