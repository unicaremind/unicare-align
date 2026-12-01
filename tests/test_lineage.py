from unicare_align import FieldLineageRow, LineageSuggestionService, TermRow


def test_lineage_suggestions_are_ranked_and_unconfirmed():
    suggestions = LineageSuggestionService().derive(
        [TermRow("patient_id", "Patient ID"), TermRow("age", "Age")],
        [FieldLineageRow("patients", "patient_id"), FieldLineageRow("patients", "age_years")],
    )
    assert [item.confidence for item in suggestions] == [1.0, 0.8]
    assert suggestions[0].term_id == "patient_id"
    assert all(item.source == "auto:field_lineage" and not item.is_confirmed for item in suggestions)


def test_empty_inputs_are_honest_empty_results():
    service = LineageSuggestionService()
    assert service.derive([], []) == []
    assert service.derive([TermRow("x", "x")], [FieldLineageRow("t", "unrelated")]) == []

