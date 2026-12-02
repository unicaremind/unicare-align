"""Tests for streaming FHIR Bulk Data ($export) NDJSON -> OMOP CDM v5.4 ETL."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from unicare_align import (
    OMOP_BULK_RULES_VERSION,
    fhir_to_omop,
    stream_fhir_ndjson_to_omop_dir,
    write_omop_parquet,
)
from unicare_align.cli import main as cli_main


def _write_bulk_dir(root: Path) -> Path:
    bulk = root / "fhir_bulk"
    bulk.mkdir()
    (bulk / "Patient.ndjson").write_text(
        "\n".join(
            [
                json.dumps({"resourceType": "Patient", "id": "P1", "gender": "male", "birthDate": "1980-03-10"}),
                json.dumps({"resourceType": "Patient", "id": "P2", "gender": "female", "birthDate": "1992-11-22"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (bulk / "Encounter.ndjson").write_text(
        json.dumps(
            {
                "resourceType": "Encounter",
                "id": "E1",
                "subject": {"reference": "Patient/P1"},
                "class": {"code": "IMP"},
                "period": {"start": "2026-10-01", "end": "2026-10-05"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (bulk / "Condition.ndjson").write_text(
        json.dumps(
            {
                "resourceType": "Condition",
                "id": "C1",
                "subject": {"reference": "Patient/P1"},
                "encounter": {"reference": "Encounter/E1"},
                "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10", "code": "E11.9"}]},
                "recordedDate": "2026-10-01",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (bulk / "Observation.ndjson").write_text(
        json.dumps(
            {
                "resourceType": "Observation",
                "id": "O1",
                "subject": {"reference": "Patient/P1"},
                "encounter": {"reference": "Encounter/E1"},
                "code": {"coding": [{"system": "http://loinc.org", "code": "2345-7"}]},
                "effectiveDateTime": "2026-10-02",
                "valueQuantity": {"value": 7.8, "code": "mmol/L"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return bulk


def test_stream_fhir_ndjson_to_omop_dir_chunked_and_deterministic(tmp_path: Path) -> None:
    bulk_dir = _write_bulk_dir(tmp_path)
    out1 = tmp_path / "omop_out_1"
    out2 = tmp_path / "omop_out_2"
    cmap = {"http://hl7.org/fhir/sid/icd-10|E11.9": 201826}

    r1 = stream_fhir_ndjson_to_omop_dir(bulk_dir, out1, concept_map=cmap, chunk_size=2)
    r2 = stream_fhir_ndjson_to_omop_dir(bulk_dir, out2, concept_map=cmap, chunk_size=2)

    assert r1.rules_version == OMOP_BULK_RULES_VERSION
    assert r1.input_resource_count == 5
    assert r1.table_counts["person"] == 2
    assert r1.table_counts["visit_occurrence"] == 1
    assert r1.table_counts["condition_occurrence"] == 1
    assert r1.table_counts["measurement"] == 1
    assert r1.unmapped_source_codes == {"measurement": 1}
    assert r1.manifest_digest == r2.manifest_digest

    person_lines = [json.loads(line) for line in (out1 / "person.ndjson").read_text(encoding="utf-8").splitlines()]
    cond_lines = [json.loads(line) for line in (out1 / "condition_occurrence.ndjson").read_text(encoding="utf-8").splitlines()]
    assert len(person_lines) == 2
    assert cond_lines[0]["condition_concept_id"] == 201826
    assert cond_lines[0]["person_id"] == person_lines[0]["person_id"]


def test_cli_bulk_fhir_to_omop(tmp_path: Path, capsys) -> None:
    bulk_dir = _write_bulk_dir(tmp_path)
    out_dir = tmp_path / "cli_omop"
    code = cli_main(
        [
            "bulk-fhir-to-omop",
            str(bulk_dir),
            "--output-dir",
            str(out_dir),
            "--chunk-size",
            "2",
        ]
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["input_resource_count"] == 5
    assert report["table_counts"]["person"] == 2
    assert (out_dir / "person.ndjson").is_file()


def test_write_omop_parquet_optional_arrow(tmp_path: Path) -> None:
    ds = fhir_to_omop(
        [{"resourceType": "Patient", "id": "P1", "gender": "female", "birthDate": "1990-01-01"}]
    )
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        with pytest.raises(ImportError, match="pyarrow"):
            write_omop_parquet(ds, tmp_path / "pq")
    else:
        written = write_omop_parquet(ds, tmp_path / "pq")
        assert "person" in written
        assert Path(written["person"]).is_file()
