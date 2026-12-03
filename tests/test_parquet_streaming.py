"""Tests for streaming Parquet de-identification and FHIR Bulk -> OMOP Parquet export."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from unicare_align import (
    PARQUET_DEID_RULES_VERSION,
    deidentify_parquet_stream,
    hmac_pseudonym,
    pipl_clinical_policy,
    stream_fhir_ndjson_to_omop_dir,
    stream_fhir_ndjson_to_omop_parquet,
)


class _FakeTable:
    def __init__(self, rows: list[dict[str, Any]], schema: tuple[str, ...] | None = None):
        self._rows = [dict(r) for r in rows]
        self.schema = schema or tuple(sorted({k for r in rows for k in r}))

    @classmethod
    def from_pylist(cls, rows: list[dict[str, Any]]) -> "_FakeTable":
        return cls(rows)

    def cast(self, schema: tuple[str, ...]) -> "_FakeTable":
        return _FakeTable(self._rows, schema=schema)

    def to_pylist(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]


class _FakeBatch:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def to_pylist(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._rows]


def _install_fake_pyarrow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install a lightweight JSON-backed pyarrow/pyarrow.parquet shim for zero-dep CI."""
    pa_mod = ModuleType("pyarrow")
    pa_mod.Table = _FakeTable  # type: ignore[attr-defined]

    pq_mod = ModuleType("pyarrow.parquet")

    class _FakeParquetFile:
        def __init__(self, path: str | Path):
            self._rows = json.loads(Path(path).read_text(encoding="utf-8"))

        def iter_batches(self, *, batch_size: int = 10_000):
            for start in range(0, len(self._rows), batch_size):
                yield _FakeBatch(self._rows[start : start + batch_size])

    class _FakeParquetWriter:
        def __init__(self, path: str | Path, schema: Any, compression: str = "snappy"):
            self._path = Path(path)
            self.schema = schema
            self.compression = compression
            self._acc: list[dict[str, Any]] = []

        def write_table(self, table: _FakeTable) -> None:
            self._acc.extend(table.to_pylist())

        def close(self) -> None:
            self._path.write_text(json.dumps(self._acc, ensure_ascii=False), encoding="utf-8")

    def _write_table(table: _FakeTable, path: str | Path) -> None:
        Path(path).write_text(json.dumps(table.to_pylist(), ensure_ascii=False), encoding="utf-8")

    def _read_table(path: str | Path) -> _FakeTable:
        return _FakeTable(json.loads(Path(path).read_text(encoding="utf-8")))

    pq_mod.ParquetFile = _FakeParquetFile  # type: ignore[attr-defined]
    pq_mod.ParquetWriter = _FakeParquetWriter  # type: ignore[attr-defined]
    pq_mod.write_table = _write_table  # type: ignore[attr-defined]
    pq_mod.read_table = _read_table  # type: ignore[attr-defined]

    pa_mod.parquet = pq_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyarrow", pa_mod)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", pq_mod)


def _has_real_pyarrow() -> bool:
    try:
        import pyarrow  # noqa: F401
        import pyarrow.parquet  # noqa: F401
        return True
    except ImportError:
        return False


def test_deidentify_parquet_stream_bounded_batches_and_determinism(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not _has_real_pyarrow():
        _install_fake_pyarrow(monkeypatch)
    import pyarrow as pa
    import pyarrow.parquet as pq

    in_path = tmp_path / "patients.parquet"
    out_path = tmp_path / "patients_deid.parquet"
    rows = [
        {"patient_id": f"P-{i:03d}", "name": f"患者{i}", "age": 30 + i, "visit_date": "2026-10-01"}
        for i in range(5)
    ]
    pq.write_table(pa.Table.from_pylist(rows), in_path)

    secret = "parquet-stream-secret-2026-hospital"
    tenant = "hosp-pq"
    report = deidentify_parquet_stream(
        in_path,
        out_path,
        pipl_clinical_policy(),
        secret=secret,
        tenant_id=tenant,
        batch_size=2,
    )

    assert report.rules_version == PARQUET_DEID_RULES_VERSION
    assert report.row_count == 5
    assert report.batch_count == 3
    assert out_path.exists()
    assert secret not in json.dumps(report.to_dict())

    out_rows = pq.read_table(out_path).to_pylist()
    assert len(out_rows) == 5
    expected_p0 = hmac_pseudonym("P-000", secret=secret, tenant_id=tenant, namespace="patient")
    assert out_rows[0]["patient_id"] == expected_p0
    assert all("患者" not in str(r.get("name", "")) for r in out_rows)


def test_stream_fhir_ndjson_to_omop_parquet_matches_ndjson_manifest_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not _has_real_pyarrow():
        _install_fake_pyarrow(monkeypatch)
    import pyarrow.parquet as pq

    fhir_ndjson = tmp_path / "bulk.ndjson"
    resources = [
        {"resourceType": "Patient", "id": "P1", "gender": "female", "birthDate": "1988-05-12"},
        {"resourceType": "Patient", "id": "P2", "gender": "male", "birthDate": "1975-09-20"},
        {
            "resourceType": "Condition",
            "id": "C1",
            "subject": {"reference": "Patient/P1"},
            "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10", "code": "E11.9"}]},
            "onsetDateTime": "2026-10-01",
        },
        {
            "resourceType": "Observation",
            "id": "O1",
            "subject": {"reference": "Patient/P2"},
            "code": {"coding": [{"system": "http://loinc.org", "code": "2345-7"}]},
            "valueQuantity": {"value": 6.8, "unit": "mmol/L"},
            "effectiveDateTime": "2026-10-02",
        },
    ]
    fhir_ndjson.write_text(
        "\n".join(json.dumps(r) for r in resources) + "\n",
        encoding="utf-8",
    )

    ndjson_out = tmp_path / "omop_ndjson"
    pq_out = tmp_path / "omop_parquet"
    cmap = {"E11.9": 201826, "2345-7": 3004501}

    rep_ndjson = stream_fhir_ndjson_to_omop_dir(fhir_ndjson, ndjson_out, concept_map=cmap, chunk_size=2)
    rep_pq = stream_fhir_ndjson_to_omop_parquet(fhir_ndjson, pq_out, concept_map=cmap, chunk_size=2)

    assert rep_pq.input_resource_count == 4
    assert rep_pq.table_counts == rep_ndjson.table_counts
    assert rep_pq.table_digests == rep_ndjson.table_digests
    assert rep_pq.manifest_digest == rep_ndjson.manifest_digest
    assert set(rep_pq.output_files) == {"person", "condition_occurrence", "measurement"}

    person_rows = pq.read_table(pq_out / "person.parquet").to_pylist()
    assert len(person_rows) == 2


def test_parquet_stream_raises_actionable_import_error_when_pyarrow_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    with pytest.raises(ImportError, match="unicare-align\\[arrow\\]"):
        deidentify_parquet_stream(
            tmp_path / "in.parquet",
            tmp_path / "out.parquet",
            pipl_clinical_policy(),
            secret="valid-secret-at-least-16-bytes",
            tenant_id="t1",
        )
