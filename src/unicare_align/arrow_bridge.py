"""Optional columnar Apache Arrow bridge (zero required runtime dependency).

``unicare-align`` core stays strictly zero-dependency. Install the optional
``pyarrow`` package (``pip install unicare-align[arrow]``) to use PyArrow
``Table`` / ``RecordBatch`` / ``RecordBatchReader`` outputs directly.

Streaming read helpers also accept any duck-typed batch object exposing
``.to_pylist()`` or ``.to_batches()`` so pipelines can stream columnar chunks
into ``QualityAccumulator``, ``detect_drift``, ``deidentify_batch``, and
``patient_grouped_split`` without holding an entire dataset in Python dicts.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .dataset import GroupedSplitResult, patient_grouped_split
from .omop import OmopDataset
from .omop_bulk import OMOP_TABLES
from .deid import BatchDeidResult, DeidPolicy, deidentify_batch
from .drift import BaselineProfile, DriftReport, detect_drift
from .quality import ProfileResult, QualityAccumulator


def _require_pyarrow() -> Any:
    try:
        import pyarrow as pa  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "pyarrow is required for Arrow Table construction; "
            "install with: pip install 'unicare-align[arrow]'"
        ) from exc
    return pa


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
    pa = _require_pyarrow()
    import pyarrow.parquet as pq  # type: ignore[import-not-found]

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


__all__ = [
    "deidentify_arrow",
    "detect_drift_arrow",
    "iter_arrow_batches_as_dicts",
    "profile_arrow",
    "split_arrow",
    "write_omop_parquet",
]
