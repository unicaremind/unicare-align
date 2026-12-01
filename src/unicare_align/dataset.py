"""AI-ready dataset contracts: patient-grouped deterministic splitting and DatasetManifest.

Prevents patient-level data leakage across train/val/test splits and produces
PHI-free, content-addressed dataset manifests suitable for model lineage and
regulatory documentation (e.g. SaMD / EU AI Act / datasheet provenance).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any, Mapping, Sequence

from .models import canonical_digest

DATASET_MANIFEST_CONTRACT_VERSION = "dataset-manifest-0.1.0"
SPLIT_RULES_VERSION = "grouped-split-0.1.0"


@dataclass(frozen=True)
class GroupedSplitResult:
    """Result of a patient/subject-grouped deterministic dataset split."""

    splits: Mapping[str, tuple[dict[str, Any], ...]]
    group_counts: Mapping[str, int]
    record_counts: Mapping[str, int]
    group_field: str
    seed: str
    split_digest: str
    rules_version: str = SPLIT_RULES_VERSION

    def verify_no_leakage(self) -> bool:
        """Verify that no group identifier appears in more than one split."""
        seen: set[str] = set()
        for rows in self.splits.values():
            local = {str(row[self.group_field]).strip() for row in rows}
            if seen & local:
                return False
            seen |= local
        return True


def _assign_bucket(group_value: str, seed: str, cumulative: Sequence[tuple[str, float]]) -> str:
    digest = hashlib.sha256(f"{seed}|{group_value}".encode("utf-8")).digest()
    unit = int.from_bytes(digest[:8], "big") / float(1 << 64)
    for name, upper in cumulative:
        if unit < upper:
            return name
    return cumulative[-1][0]


def patient_grouped_split(
    records: Sequence[Mapping[str, Any]],
    *,
    group_field: str = "patient_id",
    ratios: Sequence[tuple[str, float]] = (("train", 0.8), ("val", 0.1), ("test", 0.1)),
    seed: str = "split-v1",
) -> GroupedSplitResult:
    """Deterministically partition ``records`` so every record for a subject lands in one split.

    Fails closed if ``group_field`` is missing/blank on any record, if split names
    duplicate, or if ratios are non-positive or do not sum to 1.0 (within 1e-6).
    """
    if not isinstance(group_field, str) or not group_field.strip():
        raise ValueError("group_field is required")
    if not isinstance(seed, str) or not seed.strip():
        raise ValueError("seed is required")
    if not ratios:
        raise ValueError("ratios must be non-empty")

    names: list[str] = []
    total_ratio = 0.0
    cumulative: list[tuple[str, float]] = []
    for name, weight in ratios:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("split name must be non-empty")
        if name in names:
            raise ValueError(f"duplicate split name: {name!r}")
        if weight <= 0.0:
            raise ValueError(f"split ratio must be positive: {name}={weight}")
        names.append(name)
        total_ratio += float(weight)
        cumulative.append((name, total_ratio))
    if abs(total_ratio - 1.0) > 1e-6:
        raise ValueError(f"split ratios must sum to 1.0 (got {total_ratio})")

    buckets: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
    groups_by_split: dict[str, set[str]] = {name: set() for name in names}

    for idx, row in enumerate(records):
        raw_group = row.get(group_field)
        if raw_group is None or not str(raw_group).strip():
            raise ValueError(f"record at index {idx} is missing required group_field {group_field!r}")
        group_key = str(raw_group).strip()
        target = _assign_bucket(group_key, seed.strip(), cumulative)
        buckets[target].append(dict(row))
        groups_by_split[target].add(group_key)

    frozen_splits = {name: tuple(rows) for name, rows in buckets.items()}
    group_counts = {name: len(groups_by_split[name]) for name in names}
    record_counts = {name: len(frozen_splits[name]) for name in names}
    split_digest = canonical_digest({
        "rules_version": SPLIT_RULES_VERSION,
        "group_field": group_field,
        "seed": seed.strip(),
        "ratios": [[n, float(w)] for n, w in ratios],
        "record_counts": record_counts,
        "group_counts": group_counts,
    })
    return GroupedSplitResult(
        splits=frozen_splits,
        group_counts=group_counts,
        record_counts=record_counts,
        group_field=group_field,
        seed=seed.strip(),
        split_digest=split_digest,
    )


@dataclass(frozen=True)
class DatasetManifest:
    """PHI-free, content-addressed manifest describing an AI-ready dataset snapshot."""

    contract_version: str
    dataset_id: str
    dataset_version: str
    record_count: int
    content_digest: str
    source_snapshot_refs: tuple[str, ...]
    pipeline_version: str
    deid_policy_ref: str | None
    rules_versions: Mapping[str, str]
    cohort_summary: Mapping[str, Mapping[str, int]]
    split_summary: Mapping[str, Any] | None
    metadata: Mapping[str, str]
    manifest_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "record_count": self.record_count,
            "content_digest": self.content_digest,
            "source_snapshot_refs": list(self.source_snapshot_refs),
            "pipeline_version": self.pipeline_version,
            "deid_policy_ref": self.deid_policy_ref,
            "rules_versions": dict(sorted(self.rules_versions.items())),
            "cohort_summary": {
                col: dict(sorted(counts.items()))
                for col, counts in sorted(self.cohort_summary.items())
            },
            "split_summary": dict(self.split_summary) if self.split_summary is not None else None,
            "metadata": dict(sorted(self.metadata.items())),
            "manifest_digest": self.manifest_digest,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DatasetManifest":
        if data.get("contract_version") != DATASET_MANIFEST_CONTRACT_VERSION:
            raise ValueError(f"unsupported dataset manifest version: {data.get('contract_version')!r}")
        return cls(
            contract_version=str(data["contract_version"]),
            dataset_id=str(data["dataset_id"]),
            dataset_version=str(data["dataset_version"]),
            record_count=int(data["record_count"]),
            content_digest=str(data["content_digest"]),
            source_snapshot_refs=tuple(str(r) for r in data["source_snapshot_refs"]),
            pipeline_version=str(data["pipeline_version"]),
            deid_policy_ref=None if data.get("deid_policy_ref") is None else str(data["deid_policy_ref"]),
            rules_versions={str(k): str(v) for k, v in data.get("rules_versions", {}).items()},
            cohort_summary={
                str(col): {str(k): int(v) for k, v in counts.items()}
                for col, counts in data.get("cohort_summary", {}).items()
            },
            split_summary=None if data.get("split_summary") is None else dict(data["split_summary"]),
            metadata={str(k): str(v) for k, v in data.get("metadata", {}).items()},
            manifest_digest=str(data["manifest_digest"]),
        )


def build_dataset_manifest(
    records: Sequence[Mapping[str, Any]],
    *,
    dataset_id: str,
    dataset_version: str,
    source_snapshot_refs: Sequence[str],
    pipeline_version: str,
    deid_policy_ref: str | None = None,
    rules_versions: Mapping[str, str] | None = None,
    cohort_columns: Sequence[str] = (),
    split_result: GroupedSplitResult | None = None,
    metadata: Mapping[str, str] | None = None,
) -> DatasetManifest:
    """Compile a deterministic, PHI-free ``DatasetManifest`` for AI training or audit."""
    for label, value in (
        ("dataset_id", dataset_id),
        ("dataset_version", dataset_version),
        ("pipeline_version", pipeline_version),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} is required")
    refs = tuple(str(r).strip() for r in source_snapshot_refs if str(r).strip())
    if not refs:
        raise ValueError("at least one source_snapshot_ref is required")

    normalized_records = [dict(r) for r in records]
    content_digest = canonical_digest(normalized_records)

    cohort_summary: dict[str, dict[str, int]] = {}
    for col in cohort_columns:
        counts: dict[str, int] = {}
        for row in normalized_records:
            raw = row.get(col)
            key = "<missing>" if (raw is None or (isinstance(raw, str) and not raw.strip())) else str(raw).strip()
            counts[key] = counts.get(key, 0) + 1
        cohort_summary[col] = dict(sorted(counts.items()))

    split_summary: dict[str, Any] | None = None
    if split_result is not None:
        if not split_result.verify_no_leakage():
            raise ValueError("split_result failed patient-leakage verification")
        split_summary = {
            "group_field": split_result.group_field,
            "seed": split_result.seed,
            "group_counts": dict(split_result.group_counts),
            "record_counts": dict(split_result.record_counts),
            "split_digest": split_result.split_digest,
            "rules_version": split_result.rules_version,
        }

    rules_map = {str(k): str(v) for k, v in (rules_versions or {}).items()}
    meta_map = {str(k): str(v) for k, v in (metadata or {}).items()}
    body = {
        "contract_version": DATASET_MANIFEST_CONTRACT_VERSION,
        "dataset_id": dataset_id.strip(),
        "dataset_version": dataset_version.strip(),
        "record_count": len(normalized_records),
        "content_digest": content_digest,
        "source_snapshot_refs": list(refs),
        "pipeline_version": pipeline_version.strip(),
        "deid_policy_ref": deid_policy_ref,
        "rules_versions": dict(sorted(rules_map.items())),
        "cohort_summary": cohort_summary,
        "split_summary": split_summary,
        "metadata": dict(sorted(meta_map.items())),
    }
    manifest_digest = canonical_digest(body)
    return DatasetManifest(
        contract_version=DATASET_MANIFEST_CONTRACT_VERSION,
        dataset_id=dataset_id.strip(),
        dataset_version=dataset_version.strip(),
        record_count=len(normalized_records),
        content_digest=content_digest,
        source_snapshot_refs=refs,
        pipeline_version=pipeline_version.strip(),
        deid_policy_ref=deid_policy_ref,
        rules_versions=rules_map,
        cohort_summary=cohort_summary,
        split_summary=split_summary,
        metadata=meta_map,
        manifest_digest=manifest_digest,
    )


__all__ = [
    "DATASET_MANIFEST_CONTRACT_VERSION",
    "DatasetManifest",
    "GroupedSplitResult",
    "SPLIT_RULES_VERSION",
    "build_dataset_manifest",
    "patient_grouped_split",
]
