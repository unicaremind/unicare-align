"""Deterministic, zero-dependency clinical record linkage (EMPI) engine.

Provides pure, replayable patient/entity resolution across heterogeneous HIS,
LIS, RIS, and follow-up datasets without external dependencies or persistence:

* **Blocking keys** to avoid quadratic all-pairs comparisons.
* **Deterministic field comparators** (``exact``, ``casefold_trim``,
  ``digits_only``, ``date_iso``, ``jaro_winkler``, ``token_jaccard``).
* **Three-zone governance thresholds**: ``MATCH`` (auto-merge),
  ``CLERICAL_REVIEW`` (human review queue), and ``NON_MATCH``.
* **Deterministic Union-Find clustering** with content-addressed cluster IDs
  and auditable pairwise field-score receipts.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Mapping, Sequence

from .models import canonical_digest

LINKAGE_RULES_VERSION = "linkage-0.1.0"
SUPPORTED_COMPARATORS = (
    "exact",
    "casefold_trim",
    "digits_only",
    "date_iso",
    "jaro_winkler",
    "token_jaccard",
)


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().split())


def _digits_only(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\D+", "", str(value))


def _date_iso(value: Any) -> str:
    text = _normalize_text(value)
    if not text:
        return ""
    # Accept YYYY-MM-DD, YYYY/MM/DD, YYYYMMDD, or ISO timestamp prefix
    m = re.match(r"^(\d{4})[-/]?(\d{2})[-/]?(\d{2})", text)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else text


def jaro_winkler_similarity(a: str, b: str, *, prefix_scale: float = 0.1) -> float:
    """Deterministic Jaro-Winkler similarity in ``[0.0, 1.0]``."""
    if a == b:
        return 1.0
    len_a, len_b = len(a), len(b)
    if len_a == 0 or len_b == 0:
        return 0.0
    match_distance = max(len_a, len_b) // 2 - 1
    if match_distance < 0:
        match_distance = 0

    a_matches = [False] * len_a
    b_matches = [False] * len_b
    matches = 0

    for i in range(len_a):
        start = max(0, i - match_distance)
        end = min(i + match_distance + 1, len_b)
        for j in range(start, end):
            if b_matches[j] or a[i] != b[j]:
                continue
            a_matches[i] = True
            b_matches[j] = True
            matches += 1
            break

    if matches == 0:
        return 0.0

    t = 0
    k = 0
    for i in range(len_a):
        if not a_matches[i]:
            continue
        while not b_matches[k]:
            k += 1
        if a[i] != b[k]:
            t += 1
        k += 1
    transpositions = t / 2.0

    jaro = (
        (matches / len_a)
        + (matches / len_b)
        + ((matches - transpositions) / matches)
    ) / 3.0

    prefix = 0
    for ch_a, ch_b in zip(a[:4], b[:4]):
        if ch_a == ch_b:
            prefix += 1
        else:
            break
    return jaro + prefix * prefix_scale * (1.0 - jaro)


def compare_field(left: Any, right: Any, comparator: str) -> float | None:
    """Compare two field values; returns ``None`` if either side is missing."""
    if comparator not in SUPPORTED_COMPARATORS:
        raise ValueError(f"unsupported comparator: {comparator!r}")
    if left is None or right is None:
        return None
    if comparator == "exact":
        s_l, s_r = str(left), str(right)
        if not s_l or not s_r:
            return None
        return 1.0 if s_l == s_r else 0.0
    if comparator == "casefold_trim":
        s_l, s_r = _normalize_text(left).casefold(), _normalize_text(right).casefold()
        if not s_l or not s_r:
            return None
        return 1.0 if s_l == s_r else 0.0
    if comparator == "digits_only":
        s_l, s_r = _digits_only(left), _digits_only(right)
        if not s_l or not s_r:
            return None
        return 1.0 if s_l == s_r else 0.0
    if comparator == "date_iso":
        s_l, s_r = _date_iso(left), _date_iso(right)
        if not s_l or not s_r:
            return None
        return 1.0 if s_l == s_r else 0.0
    if comparator == "jaro_winkler":
        s_l, s_r = _normalize_text(left).casefold(), _normalize_text(right).casefold()
        if not s_l or not s_r:
            return None
        return jaro_winkler_similarity(s_l, s_r)
    if comparator == "token_jaccard":
        t_l = {tok for tok in _normalize_text(left).casefold().split() if tok}
        t_r = {tok for tok in _normalize_text(right).casefold().split() if tok}
        if not t_l or not t_r:
            return None
        return len(t_l & t_r) / len(t_l | t_r)
    raise ValueError(f"unsupported comparator: {comparator!r}")  # pragma: no cover


@dataclass(frozen=True)
class LinkageFieldRule:
    """Weighted comparison rule for a single record attribute."""

    field: str
    comparator: str = "casefold_trim"
    weight: float = 1.0
    must_match_if_present: bool = False

    def __post_init__(self) -> None:
        if not self.field.strip():
            raise ValueError("field must be non-empty")
        if self.comparator not in SUPPORTED_COMPARATORS:
            raise ValueError(f"unsupported comparator: {self.comparator!r}")
        if self.weight <= 0:
            raise ValueError("weight must be positive")


@dataclass(frozen=True)
class LinkageConfig:
    """Declarative configuration for deterministic record linkage."""

    record_id_field: str = "record_id"
    blocking_fields: tuple[str, ...] = ()
    blocking_schemes: tuple[tuple[str, ...], ...] = ()
    max_block_size: int | None = None
    rules: tuple[LinkageFieldRule, ...] = ()
    auto_merge_threshold: float = 0.85
    review_threshold: float = 0.65
    missing_field_policy: str = "ignore"  # "ignore" | "penalize"

    def __post_init__(self) -> None:
        if not self.record_id_field.strip():
            raise ValueError("record_id_field must be non-empty")
        if not self.rules:
            raise ValueError("at least one LinkageFieldRule is required")
        if not (0.0 <= self.review_threshold <= self.auto_merge_threshold <= 1.0):
            raise ValueError("thresholds must satisfy 0.0 <= review_threshold <= auto_merge_threshold <= 1.0")
        if self.missing_field_policy not in ("ignore", "penalize"):
            raise ValueError("missing_field_policy must be 'ignore' or 'penalize'")
        if self.max_block_size is not None and (isinstance(self.max_block_size, bool) or self.max_block_size < 2):
            raise ValueError("max_block_size must be an integer >= 2")


@dataclass(frozen=True)
class MatchPair:
    """Auditable pairwise linkage decision with per-field similarity breakdown."""

    left_id: str
    right_id: str
    score: float
    decision: str  # "MATCH" | "CLERICAL_REVIEW"
    field_scores: Mapping[str, float | None]
    blocked_by: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "left_id": self.left_id,
            "right_id": self.right_id,
            "score": round(self.score, 6),
            "decision": self.decision,
            "field_scores": {
                k: (None if v is None else round(v, 6))
                for k, v in sorted(self.field_scores.items())
            },
            "blocked_by": self.blocked_by,
        }


@dataclass(frozen=True)
class EntityCluster:
    """Deterministic merged cluster of record IDs representing one resolved entity."""

    cluster_id: str
    member_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "member_ids": list(self.member_ids),
            "size": len(self.member_ids),
        }


@dataclass(frozen=True)
class LinkageReport:
    """Complete, replayable record linkage output and audit digest."""

    record_count: int
    candidate_pairs_evaluated: int
    matches: tuple[MatchPair, ...]
    clerical_reviews: tuple[MatchPair, ...]
    clusters: tuple[EntityCluster, ...]
    record_to_cluster: Mapping[str, str]
    report_digest: str
    rules_version: str = LINKAGE_RULES_VERSION
    skipped_blocks: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "record_count": self.record_count,
            "candidate_pairs_evaluated": self.candidate_pairs_evaluated,
            "match_count": len(self.matches),
            "clerical_review_count": len(self.clerical_reviews),
            "cluster_count": len(self.clusters),
            "matches": [m.to_dict() for m in self.matches],
            "clerical_reviews": [r.to_dict() for r in self.clerical_reviews],
            "clusters": [c.to_dict() for c in self.clusters],
            "record_to_cluster": dict(sorted(self.record_to_cluster.items())),
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }
        if self.skipped_blocks:
            payload["skipped_blocks"] = [dict(b) for b in self.skipped_blocks]
        return payload


def _block_key(record: Mapping[str, Any], blocking_fields: tuple[str, ...]) -> str:
    if not blocking_fields:
        return "__ALL__"
    parts: list[str] = []
    for field in blocking_fields:
        val = record.get(field)
        norm = _date_iso(val) if "date" in field.lower() or "birth" in field.lower() else _normalize_text(val).casefold()
        parts.append(f"{field}={norm}")
    return "|".join(parts)


class _UnionFind:
    def __init__(self, items: Sequence[str]) -> None:
        self.parent = {item: item for item in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if ra < rb:
            self.parent[rb] = ra
        else:
            self.parent[ra] = rb


def link_records(
    records: Sequence[Mapping[str, Any]],
    config: LinkageConfig,
) -> LinkageReport:
    """Deterministically link and cluster records using blocking and weighted rules."""
    indexed: list[tuple[str, Mapping[str, Any]]] = []
    seen_ids: set[str] = set()
    for idx, row in enumerate(records):
        raw_id = row.get(config.record_id_field)
        if raw_id is None or not str(raw_id).strip():
            raise ValueError(f"record at index {idx} is missing {config.record_id_field!r}")
        rec_id = str(raw_id).strip()
        if rec_id in seen_ids:
            raise ValueError(f"duplicate record id: {rec_id!r}")
        seen_ids.add(rec_id)
        indexed.append((rec_id, row))

    # Deterministic order by record_id
    indexed.sort(key=lambda item: item[0])

    # Partition into blocks (single blocking_fields or multi-pass blocking_schemes)
    schemes: tuple[tuple[str, ...], ...] = (
        config.blocking_schemes if config.blocking_schemes else (config.blocking_fields,)
    )
    blocks: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for s_idx, scheme in enumerate(schemes):
        prefix = f"s{s_idx}:" if len(schemes) > 1 else ""
        for item in indexed:
            bkey = prefix + _block_key(item[1], scheme)
            blocks.setdefault(bkey, []).append(item)

    uf = _UnionFind([rec_id for rec_id, _ in indexed])
    matches: list[MatchPair] = []
    reviews: list[MatchPair] = []
    skipped_blocks: list[dict[str, Any]] = []
    evaluated_pairs: set[tuple[str, str]] = set()
    candidate_pairs = 0

    for bkey in sorted(blocks):
        bucket = blocks[bkey]
        n = len(bucket)
        if config.max_block_size is not None and n > config.max_block_size:
            skipped_blocks.append({
                "block_key": bkey,
                "size": n,
                "max_block_size": config.max_block_size,
            })
            continue
        for i in range(n):
            left_id, left_row = bucket[i]
            for j in range(i + 1, n):
                right_id, right_row = bucket[j]
                pair_key = (left_id, right_id) if left_id < right_id else (right_id, left_id)
                if pair_key in evaluated_pairs:
                    continue
                evaluated_pairs.add(pair_key)
                candidate_pairs += 1

                field_scores: dict[str, float | None] = {}
                weighted_sum = 0.0
                weight_total = 0.0
                vetoed = False

                for rule in config.rules:
                    sim = compare_field(left_row.get(rule.field), right_row.get(rule.field), rule.comparator)
                    field_scores[rule.field] = sim
                    if sim is None:
                        if config.missing_field_policy == "penalize":
                            weight_total += rule.weight
                        continue
                    if rule.must_match_if_present and sim < 1.0:
                        vetoed = True
                        break
                    weighted_sum += sim * rule.weight
                    weight_total += rule.weight

                if vetoed or weight_total == 0.0:
                    continue

                score = weighted_sum / weight_total
                if score >= config.auto_merge_threshold:
                    uf.union(left_id, right_id)
                    matches.append(
                        MatchPair(
                            left_id=left_id,
                            right_id=right_id,
                            score=score,
                            decision="MATCH",
                            field_scores=field_scores,
                            blocked_by=bkey,
                        )
                    )
                elif score >= config.review_threshold:
                    reviews.append(
                        MatchPair(
                            left_id=left_id,
                            right_id=right_id,
                            score=score,
                            decision="CLERICAL_REVIEW",
                            field_scores=field_scores,
                            blocked_by=bkey,
                        )
                    )

    groups: dict[str, list[str]] = {}
    for rec_id, _ in indexed:
        root = uf.find(rec_id)
        groups.setdefault(root, []).append(rec_id)

    clusters: list[EntityCluster] = []
    record_to_cluster: dict[str, str] = {}
    for members in sorted(groups.values(), key=lambda m: m[0]):
        sorted_members = tuple(sorted(members))
        cid = "empi-" + sha256("|".join(sorted_members).encode("utf-8")).hexdigest()[:16]
        clusters.append(EntityCluster(cluster_id=cid, member_ids=sorted_members))
        for mid in sorted_members:
            record_to_cluster[mid] = cid

    digest = canonical_digest({
        "rules_version": LINKAGE_RULES_VERSION,
        "record_count": len(indexed),
        "matches": [m.to_dict() for m in matches],
        "clerical_reviews": [r.to_dict() for r in reviews],
        "clusters": [c.to_dict() for c in clusters],
    })
    return LinkageReport(
        record_count=len(indexed),
        candidate_pairs_evaluated=candidate_pairs,
        matches=tuple(matches),
        clerical_reviews=tuple(reviews),
        clusters=tuple(clusters),
        record_to_cluster=record_to_cluster,
        report_digest=digest,
        skipped_blocks=tuple(skipped_blocks),
    )


def default_patient_linkage_config() -> LinkageConfig:
    """Reference EMPI linkage configuration for clinical patient records."""
    return LinkageConfig(
        record_id_field="record_id",
        blocking_fields=("birth_date", "gender"),
        rules=(
            LinkageFieldRule("national_id", "digits_only", weight=3.0, must_match_if_present=True),
            LinkageFieldRule("patient_name", "jaro_winkler", weight=2.0),
            LinkageFieldRule("birth_date", "date_iso", weight=2.0, must_match_if_present=True),
            LinkageFieldRule("gender", "casefold_trim", weight=1.0),
            LinkageFieldRule("phone", "digits_only", weight=1.5),
        ),
        auto_merge_threshold=0.85,
        review_threshold=0.65,
    )


__all__ = [
    "EntityCluster",
    "LINKAGE_RULES_VERSION",
    "LinkageConfig",
    "LinkageFieldRule",
    "LinkageReport",
    "MatchPair",
    "SUPPORTED_COMPARATORS",
    "compare_field",
    "default_patient_linkage_config",
    "jaro_winkler_similarity",
    "link_records",
]
