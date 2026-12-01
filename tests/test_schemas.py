import json
from pathlib import Path

import pytest

from unicare_align import (
    DataEngine,
    Pipeline,
    PipelineStage,
    Snapshot,
    build_semantic_handoff,
    handoff_to_dict,
    list_schemas,
    load_schema,
    processing_result_to_dict,
)


ROOT = Path(__file__).parents[1]


def test_schema_documents_match_serialized_contract_shapes():
    processing_schema = json.loads((ROOT / "schemas/processing-result-0.3.0.json").read_text())
    handoff_schema = json.loads((ROOT / "schemas/semantic-handoff-0.3.0.json").read_text())
    result = DataEngine().process(
        Snapshot("input://1", {"value": 1}),
        Pipeline("p1", (PipelineStage("copy", lambda value: value),)),
    )
    handoff = build_semantic_handoff(result, tenant_id="tenant-a", handoff_id="h1", purpose="replay_support")
    assert set(processing_result_to_dict(result)) == set(processing_schema["properties"])
    assert set(handoff_to_dict(handoff)) == set(handoff_schema["properties"])
    assert processing_schema["properties"]["contract_version"]["const"] == "processing-result-0.3.0"
    assert handoff_schema["properties"]["source_snapshot_digest"]["pattern"] == "^[0-9a-f]{64}$"


def test_packaged_schemas_match_root_schemas_byte_for_byte():
    root_files = sorted((ROOT / "schemas").glob("*.json"))
    expected_names = tuple(path.stem for path in root_files)
    assert list_schemas() == expected_names
    for path in root_files:
        packaged = load_schema(path.stem)
        assert packaged == json.loads(path.read_text(encoding="utf-8"))
        assert load_schema(path.name) == packaged


def test_load_schema_rejects_unknown_or_traversal_names():
    for bad in ("", "   ", "nonexistent-0.1.0", "../pyproject", "a/b"):
        with pytest.raises(ValueError):
            load_schema(bad)
