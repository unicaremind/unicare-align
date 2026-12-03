"""Optional columnar Apache Arrow & streaming Parquet bridge (zero required runtime dependency).

``unicare-align`` core stays strictly zero-dependency. Install the optional
``pyarrow`` package (``pip install unicare-align[arrow]``) to use PyArrow
``Table`` / ``RecordBatch`` / ``RecordBatchReader`` and streaming Parquet
batch de-identification / OMOP bulk Parquet export directly.

Streaming read helpers also accept any duck-typed batch object exposing
``.to_pylist()`` or ``.to_batches()`` so pipelines can stream columnar chunks
into ``QualityAccumulator``, ``detect_drift``, ``deidentify_batch``, and
``patient_grouped_split`` without holding an entire dataset in Python dicts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .dataset import GroupedSplitResult, patient_grouped_split
from .deid import BatchDeidResult, DeidPolicy, deidentify_batch
from .drift import BaselineProfile, DriftReport, detect_drift
from .models import canonical_digest
from .omop import OMOP_CDM_VERSION, OmopDataset, fhir_to_omop
from .omop_bulk import (
    OMOP_BULK_RULES_VERSION,
    OMOP_TABLES,
    OmopBulkReport,
    _iter_ndjson_chunks,
    _resolve_ndjson_paths,
)
from .quality import ProfileResult, QualityAccumulator

PARQUET_DEID_RULES_VERSION = "parquet-deid-0.1.0"


@dataclass(frozen=True)
class ParquetDeidReport:
    """PHI-free audit report for a bounded-memory streaming Parquet de-identification run."""

    input_files: tuple[str, ...]
    output_path: str
    policy_name: str
    policy_version: str
    row_count: int
    batch_count: int
    actions_counts: dict[str, int]
    input_digest: str
    output_digest: str
    report_digest: str
    rules_version: str = PARQUET_DEID_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_files": list(self.input_files),
            "output_path": self.output_path,
            "policy_name": self.policy_name,
            "policy_version": self.policy_version,
            "row_count": self.row_count,
            "batch_count": self.batch_count,
            "actions_counts": dict(sorted(self.actions_counts.items())),
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def _require_pyarrow() -> Any:
    try:
        import pyarrow as pa  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "pyarrow is required for Arrow/Parquet operations; "
            "install with: pip install 'unicare-align[arrow]'"
        ) from exc
    return pa


def _require_pyarrow_parquet() -> tuple[Any, Any]:
    pa = _require_pyarrow()
    try:
        import pyarrow.parquet as pq  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "pyarrow.parquet is required for Parquet operations; "
            "install with: pip install 'unicare-align[arrow]'"
        ) from exc
    return pa, pq


def _resolve_parquet_paths(input_paths: str | Path | Sequence[str | Path]) -> list[Path]:
    raw_list: list[Path]
    if isinstance(input_paths, (str, Path)):
        p = Path(input_paths)
        if p.is_dir():
            raw_list = sorted(c for c in p.iterdir() if c.is_file() and c.suffix == ".parquet")
        else:
            raw_list = [p]
    else:
        raw_list = []
        for item in input_paths:
            p = Path(item)
            if p.is_dir():
                raw_list.extend(
                    sorted(c for c in p.iterdir() if c.is_file() and c.suffix == ".parquet")
                )
            else:
                raw_list.append(p)
    if not raw_list:
        raise ValueError("No .parquet input files found")
    return raw_list


def iter_arrow_batches_as_dicts(
    source: Any,
    *,
    batch_size: int = 10_000,
) -> Iterator[list[dict[str, Any]]]:
    """Yield chunks of Python dicts from a PyArrow Table/RecordBatch/Reader or duck-typed batches."""
    if hasattr(source, "to_batches") and callable(source.to_batches):
        for batch in source.to_batches(max_chunksize=batch_size):
            rows = batch.to_pylist()
            if rows:
                yield rows
        return
    if hasattr(source, "to_pylist") and callable(source.to_pylist):
        rows = source.to_pylist()
        for start in range(0, len(rows), batch_size):
            yield rows[start:start + batch_size]
        return
    if isinstance(source, Iterable):
        for item in source:
            if hasattr(item, "to_pylist") and callable(item.to_pylist):
                rows = item.to_pylist()
                if rows:
                    yield rows
            elif isinstance(item, list):
                if item:
                    yield item
            else:
                raise TypeError(f"unsupported Arrow batch element type: {type(item).__name__}")
        return
    raise TypeError(f"unsupported Arrow source type: {type(source).__name__}")


def profile_arrow(
    source: Any,
    spec: Any,
    *,
    batch_size: int = 10_000,
    now: datetime | None = None,
    strict_determinism: bool = False,
    max_unique_tracked: int | None = None,
) -> ProfileResult:
    """Stream columnar Arrow batches through ``QualityAccumulator``."""
    acc = QualityAccumulator(spec, max_unique_tracked=max_unique_tracked)
    for chunk in iter_arrow_batches_as_dicts(source, batch_size=batch_size):
        acc.update(chunk)
    return acc.finalize(now=now, strict_determinism=strict_determinism)


def detect_drift_arrow(
    source: Any,
    baseline: BaselineProfile,
    *,
    batch_size: int = 10_000,
    **thresholds: float,
) -> DriftReport:
    """Evaluate drift over an Arrow Table / RecordBatch stream against ``baseline``."""
    def _row_stream() -> Iterator[dict[str, Any]]:
        for chunk in iter_arrow_batches_as_dicts(source, batch_size=batch_size):
            yield from chunk

    return detect_drift(_row_stream(), baseline, **thresholds)


def deidentify_arrow(
    table: Any,
    policy: DeidPolicy,
    *,
    secret: bytes | str,
    tenant_id: str,
) -> tuple[Any, BatchDeidResult]:
    """De-identify an Arrow Table and return ``(pa.Table, BatchDeidResult)``."""
    pa = _require_pyarrow()
    rows: list[dict[str, Any]] = []
    for chunk in iter_arrow_batches_as_dicts(table):
        rows.extend(chunk)
    res = deidentify_batch(rows, policy, secret=secret, tenant_id=tenant_id)
    return pa.Table.from_pylist(list(res.records)), res


def deidentify_parquet_stream(
    input_paths: str | Path | Sequence[str | Path],
    output_path: str | Path,
    policy: DeidPolicy,
    *,
    secret: bytes | str,
    tenant_id: str,
    batch_size: int = 10_000,
    compression: str = "snappy",
) -> ParquetDeidReport:
    """Stream Parquet file(s) in bounded-memory batches through ``deidentify_batch`` to Parquet."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    pa, pq = _require_pyarrow_parquet()
    paths = _resolve_parquet_paths(input_paths)
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    in_hasher = sha256()
    out_hasher = sha256()
    actions_counts: dict[str, int] = {}
    row_count = 0
    batch_count = 0
    writer: Any = None

    try:
        for path in paths:
            pf = pq.ParquetFile(path)
            for rec_batch in pf.iter_batches(batch_size=batch_size):
                rows = rec_batch.to_pylist()
                if not rows:
                    continue
                res = deidentify_batch(rows, policy, secret=secret, tenant_id=tenant_id)
                in_hasher.update(res.input_digest.encode("ascii"))
                out_hasher.update(res.output_digest.encode("ascii"))
                for action, cnt in res.actions_counts.items():
                    actions_counts[action] = actions_counts.get(action, 0) + cnt
                row_count += len(res.records)
                batch_count += 1

                out_table = pa.Table.from_pylist(list(res.records))
                if writer is None:
                    writer = pq.ParquetWriter(out_file, out_table.schema, compression=compression)
                else:
                    out_table = out_table.cast(writer.schema)
                writer.write_table(out_table)
    finally:
        if writer is not None:
            writer.close()

    in_digest = in_hasher.hexdigest()
    out_digest = out_hasher.hexdigest()
    body = {
        "policy_name": policy.name,
        "policy_version": policy.version,
        "row_count": row_count,
        "batch_count": batch_count,
        "actions_counts": dict(sorted(actions_counts.items())),
        "input_digest": in_digest,
        "output_digest": out_digest,
        "rules_version": PARQUET_DEID_RULES_VERSION,
    }
    return ParquetDeidReport(
        input_files=tuple(str(p) for p in paths),
        output_path=str(out_file),
        policy_name=policy.name,
        policy_version=policy.version,
        row_count=row_count,
        batch_count=batch_count,
        actions_counts=actions_counts,
        input_digest=in_digest,
        output_digest=out_digest,
        report_digest=canonical_digest(body),
    )


def split_arrow(
    table: Any,
    *,
    group_field: str = "patient_id",
    ratios: Sequence[tuple[str, float]] = (("train", 0.8), ("val", 0.1), ("test", 0.1)),
    seed: str = "split-v1",
) -> tuple[dict[str, Any], GroupedSplitResult]:
    """Patient-grouped leakage-free split returning ``({split: pa.Table}, GroupedSplitResult)``."""
    pa = _require_pyarrow()
    rows: list[dict[str, Any]] = []
    for chunk in iter_arrow_batches_as_dicts(table):
        rows.extend(chunk)
    split = patient_grouped_split(rows, group_field=group_field, ratios=ratios, seed=seed)
    tables = {name: pa.Table.from_pylist(list(split_rows)) for name, split_rows in split.splits.items()}
    return tables, split


def write_omop_parquet(
    dataset: OmopDataset,
    output_dir: str | Path,
) -> dict[str, str]:
    """Write non-empty OMOP CDM v5.4 tables from ``dataset`` to Parquet files (requires ``[arrow]``)."""
    pa, pq = _require_pyarrow_parquet()

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    for table_name in OMOP_TABLES:
        rows = list(getattr(dataset, table_name))
        if not rows:
            continue
        dest = out_dir / f"{table_name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows), dest)
        written[table_name] = str(dest)
    return written


def stream_fhir_ndjson_to_omop_parquet(
    input_paths: str | Path | Sequence[str | Path],
    output_dir: str | Path,
    *,
    concept_map: Mapping[str, int] | None = None,
    chunk_size: int = 5_000,
    compression: str = "snappy",
) -> OmopBulkReport:
    """Stream FHIR Bulk NDJSON file(s) into per-table OMOP CDM v5.4 Parquet files (requires ``[arrow]``)."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    pa, pq = _require_pyarrow_parquet()
    paths = _resolve_ndjson_paths(input_paths)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {t: 0 for t in OMOP_TABLES}
    hashers = {t: sha256() for t in OMOP_TABLES}
    unmapped: dict[str, int] = {}
    output_files: dict[str, str] = {}
    writers: dict[str, Any] = {}
    total_resources = 0

    try:
        for chunk in _iter_ndjson_chunks(paths, chunk_size=chunk_size):
            total_resources += len(chunk)
            ds = fhir_to_omop(chunk, concept_map=concept_map)
            for domain, cnt in ds.unmapped_source_codes.items():
                unmapped[domain] = unmapped.get(domain, 0) + cnt
            for t in OMOP_TABLES:
                rows = list(getattr(ds, t))
                if not rows:
                    continue
                h = hashers[t]
                for row in rows:
                    line = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                    h.update(line.encode("utf-8"))
                    counts[t] += 1
                tbl = pa.Table.from_pylist(rows)
                if t not in writers:
                    dest = out_dir / f"{t}.parquet"
                    writers[t] = pq.ParquetWriter(dest, tbl.schema, compression=compression)
                    output_files[t] = str(dest)
                else:
                    tbl = tbl.cast(writers[t].schema)
                writers[t].write_table(tbl)
    finally:
        for w in writers.values():
            w.close()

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
    "PARQUET_DEID_RULES_VERSION",
    "ParquetDeidReport",
    "deidentify_arrow",
    "deidentify_parquet_stream",
    "detect_drift_arrow",
    "iter_arrow_batches_as_dicts",
    "profile_arrow",
    "split_arrow",
    "stream_fhir_ndjson_to_omop_parquet",
    "write_omop_parquet",
]
