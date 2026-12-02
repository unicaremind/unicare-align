"""Zero-dependency streaming FHIR Bulk Data ($export) NDJSON -> OMOP CDM v5.4 ETL.

Processes arbitrarily large FHIR Bulk Data ``.ndjson`` files (or a directory of
``.ndjson`` files) in bounded-memory chunks, writing deterministic per-table
OMOP CDM v5.4 ``.ndjson`` files (``person.ndjson``, ``visit_occurrence.ndjson``,
``condition_occurrence.ndjson``, ``measurement.ndjson``, ``drug_exposure.ndjson``,
``procedure_occurrence.ndjson``) with per-table streaming SHA-256 digests and a
canonical ``manifest_digest``.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .models import canonical_digest
from .omop import OMOP_CDM_VERSION, fhir_to_omop

OMOP_BULK_RULES_VERSION = "omop-bulk-5.4-0.1.0"

OMOP_TABLES: tuple[str, ...] = (
    "person",
    "visit_occurrence",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
    "procedure_occurrence",
)


@dataclass(frozen=True)
class OmopBulkReport:
    """Deterministic audit report for a streaming FHIR Bulk -> OMOP CDM v5.4 run."""

    cdm_version: str
    rules_version: str
    input_resource_count: int
    table_counts: dict[str, int]
    table_digests: dict[str, str]
    unmapped_source_codes: dict[str, int]
    output_files: dict[str, str]
    manifest_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cdm_version": self.cdm_version,
            "rules_version": self.rules_version,
            "input_resource_count": self.input_resource_count,
            "table_counts": dict(self.table_counts),
            "table_digests": dict(self.table_digests),
            "unmapped_source_codes": dict(sorted(self.unmapped_source_codes.items())),
            "output_files": dict(self.output_files),
            "manifest_digest": self.manifest_digest,
        }


def _resolve_ndjson_paths(input_paths: str | Path | Sequence[str | Path]) -> list[Path]:
    raw_list: list[Path]
    if isinstance(input_paths, (str, Path)):
        p = Path(input_paths)
        if p.is_dir():
            raw_list = sorted(child for child in p.iterdir() if child.is_file() and child.suffix == ".ndjson")
        else:
            raw_list = [p]
    else:
        raw_list = []
        for item in input_paths:
            p = Path(item)
            if p.is_dir():
                raw_list.extend(sorted(child for child in p.iterdir() if child.is_file() and child.suffix == ".ndjson"))
            else:
                raw_list.append(p)
    if not raw_list:
        raise ValueError("No FHIR .ndjson input files found")
    return raw_list


def _iter_ndjson_chunks(paths: Sequence[Path], *, chunk_size: int) -> Iterator[list[dict[str, Any]]]:
    buf: list[dict[str, Any]] = []
    for path in paths:
        with path.open("r", encoding="utf-8") as fh:
            for line_no, raw in enumerate(fh, start=1):
                text = raw.strip()
                if not text:
                    continue
                obj = json.loads(text)
                if not isinstance(obj, dict):
                    raise ValueError(f"{path}:{line_no}: NDJSON line must be a JSON object")
                buf.append(obj)
                if len(buf) >= chunk_size:
                    yield buf
                    buf = []
    if buf:
        yield buf


def stream_fhir_ndjson_to_omop_dir(
    input_paths: str | Path | Sequence[str | Path],
    output_dir: str | Path,
    *,
    concept_map: Mapping[str, int] | None = None,
    chunk_size: int = 5_000,
) -> OmopBulkReport:
    """Stream FHIR Bulk NDJSON file(s) into per-table OMOP CDM v5.4 NDJSON files."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    paths = _resolve_ndjson_paths(input_paths)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {t: 0 for t in OMOP_TABLES}
    hashers = {t: sha256() for t in OMOP_TABLES}
    unmapped: dict[str, int] = {}
    output_files: dict[str, str] = {}
    handles: dict[str, Any] = {}
    total_resources = 0

    try:
        for t in OMOP_TABLES:
            dest = out_dir / f"{t}.ndjson"
            handles[t] = dest.open("w", encoding="utf-8")
            output_files[t] = str(dest)

        for chunk in _iter_ndjson_chunks(paths, chunk_size=chunk_size):
            total_resources += len(chunk)
            ds = fhir_to_omop(chunk, concept_map=concept_map)
            for domain, cnt in ds.unmapped_source_codes.items():
                unmapped[domain] = unmapped.get(domain, 0) + cnt
            for t in OMOP_TABLES:
                rows = getattr(ds, t)
                if not rows:
                    continue
                fh = handles[t]
                h = hashers[t]
                for row in rows:
                    line = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                    fh.write(line)
                    h.update(line.encode("utf-8"))
                    counts[t] += 1
    finally:
        for fh in handles.values():
            fh.close()

    table_digests = {t: hashers[t].hexdigest() for t in OMOP_TABLES}
    manifest_digest = canonical_digest(
        {
            "cdm_version": OMOP_CDM_VERSION,
            "rules_version": OMOP_BULK_RULES_VERSION,
            "input_resource_count": total_resources,
            "table_counts": counts,
            "table_digests": table_digests,
            "unmapped_source_codes": dict(sorted(unmapped.items())),
        }
    )

    return OmopBulkReport(
        cdm_version=OMOP_CDM_VERSION,
        rules_version=OMOP_BULK_RULES_VERSION,
        input_resource_count=total_resources,
        table_counts=counts,
        table_digests=table_digests,
        unmapped_source_codes=unmapped,
        output_files=output_files,
        manifest_digest=manifest_digest,
    )


__all__ = [
    "OMOP_BULK_RULES_VERSION",
    "OMOP_TABLES",
    "OmopBulkReport",
    "stream_fhir_ndjson_to_omop_dir",
]
