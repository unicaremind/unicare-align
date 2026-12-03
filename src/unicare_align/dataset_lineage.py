"""Zero-dependency cross-job dataset lineage DAG, provenance audit, and recall impact tracer.

Links upstream sources and ``unicare-align`` governance outputs
(``source`` -> ``deid_batch`` -> ``omop`` -> ``cohort`` -> ``rag_index`` /
``dataset_manifest`` / ``multimodal_package`` -> ``model_run``) into a
deterministic, tamper-evident DAG with two regulatory capabilities:

1. **Backward Provenance Audit** (``trace_provenance``): given a downstream
   ``dataset_manifest`` or ``model_run``, proves the complete upstream chain of
   sources, de-identification policies, and cryptographic digests (FDA/NMPA
   auditability).
2. **Forward Consent-Withdrawal & Recall Impact** (``trace_recall_impact``):
   given a recalled ``source_id`` or a withdrawn pseudonymized
   ``patient_token`` (never raw PHI), deterministically identifies every
   tainted downstream cohort, RAG chunk index, dataset manifest, and model run
   that must be invalidated or rebuilt.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .models import canonical_digest

DATASET_LINEAGE_RULES_VERSION = "dataset-lineage-0.1.0"

SUPPORTED_NODE_TYPES = frozenset({
    "source",
    "deid_batch",
    "omop",
    "cohort",
    "rag_index",
    "dataset_manifest",
    "multimodal_package",
    "model_run",
})

_RECALL_ACTION_BY_TYPE: Mapping[str, str] = {
    "deid_batch": "quarantine_deid_batch",
    "omop": "rebuild_omop_tables",
    "cohort": "rebuild_cohort",
    "rag_index": "purge_and_reindex_rag_vectors",
    "dataset_manifest": "invalidate_dataset_manifest",
    "multimodal_package": "invalidate_multimodal_package",
    "model_run": "quarantine_and_retrain_model",
}


@dataclass(frozen=True)
class LineageNode:
    """Single immutable artifact or processing stage in a clinical AI lineage DAG."""

    node_id: str
    node_type: str
    digest: str
    rules_version: str = ""
    patient_tokens: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not str(self.node_id or "").strip():
            raise ValueError("LineageNode.node_id must be non-empty")
        if self.node_type not in SUPPORTED_NODE_TYPES:
            raise ValueError(
                f"unsupported node_type {self.node_type!r}; expected one of "
                f"{sorted(SUPPORTED_NODE_TYPES)}"
            )
        if not str(self.digest or "").strip():
            raise ValueError("LineageNode.digest must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_type": self.node_type,
            "digest": self.digest,
            "rules_version": self.rules_version,
            "patient_tokens": sorted(set(self.patient_tokens)),
            "metadata": dict(sorted(self.metadata.items())),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "LineageNode":
        return cls(
            node_id=str(raw["node_id"]),
            node_type=str(raw["node_type"]),
            digest=str(raw["digest"]),
            rules_version=str(raw.get("rules_version") or ""),
            patient_tokens=tuple(str(t) for t in (raw.get("patient_tokens") or ())),
            metadata=dict(raw.get("metadata") or {}),
        )


@dataclass(frozen=True)
class LineageEdge:
    """Directed transformation edge ``source_id -> target_id``."""

    source_id: str
    target_id: str
    transform: str
    policy_ref: str = ""

    def __post_init__(self) -> None:
        if not str(self.source_id or "").strip() or not str(self.target_id or "").strip():
            raise ValueError("LineageEdge source_id and target_id must be non-empty")
        if self.source_id == self.target_id:
            raise ValueError(f"self-loop edge is forbidden: {self.source_id!r}")
        if not str(self.transform or "").strip():
            raise ValueError("LineageEdge.transform must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "target_id": self.target_id,
            "transform": self.transform,
            "policy_ref": self.policy_ref,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "LineageEdge":
        return cls(
            source_id=str(raw["source_id"]),
            target_id=str(raw["target_id"]),
            transform=str(raw["transform"]),
            policy_ref=str(raw.get("policy_ref") or ""),
        )


@dataclass(frozen=True)
class LineageGraph:
    """Deterministic, tamper-evident lineage DAG across healthcare AI pipelines."""

    graph_id: str
    nodes: tuple[LineageNode, ...]
    edges: tuple[LineageEdge, ...]
    graph_digest: str
    rules_version: str = DATASET_LINEAGE_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "graph_digest": self.graph_digest,
            "rules_version": self.rules_version,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "LineageGraph":
        return cls(
            graph_id=str(raw["graph_id"]),
            nodes=tuple(LineageNode.from_dict(n) for n in (raw.get("nodes") or ())),
            edges=tuple(LineageEdge.from_dict(e) for e in (raw.get("edges") or ())),
            graph_digest=str(raw["graph_digest"]),
            rules_version=str(raw.get("rules_version") or DATASET_LINEAGE_RULES_VERSION),
        )


@dataclass(frozen=True)
class LineageVerificationReport:
    """Integrity verification result (acyclicity, referential integrity, digest match)."""

    valid: bool
    cycle_detected: bool
    dangling_edges: tuple[dict[str, str], ...]
    digest_mismatch: bool
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "cycle_detected": self.cycle_detected,
            "dangling_edges": list(self.dangling_edges),
            "digest_mismatch": self.digest_mismatch,
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class ProvenanceChain:
    """Backward regulatory audit trail from a downstream artifact to its upstream sources."""

    target_id: str
    ancestor_ids: tuple[str, ...]
    root_source_ids: tuple[str, ...]
    edges: tuple[LineageEdge, ...]
    chain_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "ancestor_ids": list(self.ancestor_ids),
            "root_source_ids": list(self.root_source_ids),
            "edges": [e.to_dict() for e in self.edges],
            "chain_digest": self.chain_digest,
        }


@dataclass(frozen=True)
class RecallImpactReport:
    """Forward blast-radius report for source recall or patient consent withdrawal."""

    trigger_kind: str
    trigger_ref: str
    seed_node_ids: tuple[str, ...]
    affected_node_ids: tuple[str, ...]
    affected_by_type: Mapping[str, tuple[str, ...]]
    recommended_actions: tuple[dict[str, str], ...]
    report_digest: str
    rules_version: str = DATASET_LINEAGE_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_kind": self.trigger_kind,
            "trigger_ref": self.trigger_ref,
            "seed_node_ids": list(self.seed_node_ids),
            "affected_node_ids": list(self.affected_node_ids),
            "affected_by_type": {k: list(v) for k, v in sorted(self.affected_by_type.items())},
            "recommended_actions": list(self.recommended_actions),
            "report_digest": self.report_digest,
            "rules_version": self.rules_version,
        }


def _compute_graph_digest(
    graph_id: str,
    nodes: Sequence[LineageNode],
    edges: Sequence[LineageEdge],
    rules_version: str,
) -> str:
    return canonical_digest({
        "graph_id": graph_id,
        "nodes": [n.to_dict() for n in nodes],
        "edges": [e.to_dict() for e in edges],
        "rules_version": rules_version,
    })


def build_lineage_graph(
    nodes: Sequence[LineageNode],
    edges: Sequence[LineageEdge],
    *,
    graph_id: str = "lineage-v1",
) -> LineageGraph:
    """Build a canonical, tamper-evident ``LineageGraph``."""
    if not str(graph_id or "").strip():
        raise ValueError("graph_id must be non-empty")

    seen_ids: set[str] = set()
    for node in nodes:
        if node.node_id in seen_ids:
            raise ValueError(f"duplicate node_id in lineage graph: {node.node_id!r}")
        seen_ids.add(node.node_id)

    sorted_nodes = tuple(sorted(nodes, key=lambda n: n.node_id))
    sorted_edges = tuple(
        sorted(edges, key=lambda e: (e.source_id, e.target_id, e.transform, e.policy_ref))
    )
    digest = _compute_graph_digest(
        graph_id, sorted_nodes, sorted_edges, DATASET_LINEAGE_RULES_VERSION
    )
    return LineageGraph(
        graph_id=graph_id,
        nodes=sorted_nodes,
        edges=sorted_edges,
        graph_digest=digest,
    )


def verify_lineage_graph(graph: LineageGraph) -> LineageVerificationReport:
    """Verify DAG acyclicity, edge endpoint integrity, and tamper-evident digest."""
    errors: list[str] = []
    node_ids = {n.node_id for n in graph.nodes}

    dangling: list[dict[str, str]] = []
    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    indegree: dict[str, int] = {nid: 0 for nid in node_ids}

    for edge in graph.edges:
        if edge.source_id not in node_ids or edge.target_id not in node_ids:
            dangling.append({"source_id": edge.source_id, "target_id": edge.target_id})
            errors.append(f"dangling edge: {edge.source_id!r} -> {edge.target_id!r}")
        else:
            adj[edge.source_id].append(edge.target_id)
            indegree[edge.target_id] += 1

    # Kahn topological sort for cycle detection
    q = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    visited_count = 0
    while q:
        curr = q.popleft()
        visited_count += 1
        for nxt in adj[curr]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)
    cycle_detected = visited_count != len(node_ids)
    if cycle_detected:
        errors.append("lineage graph contains a cycle (must be a DAG)")

    expected_digest = _compute_graph_digest(
        graph.graph_id, graph.nodes, graph.edges, graph.rules_version
    )
    digest_mismatch = expected_digest != graph.graph_digest
    if digest_mismatch:
        errors.append("graph_digest mismatch (possible tampering)")

    return LineageVerificationReport(
        valid=not errors,
        cycle_detected=cycle_detected,
        dangling_edges=tuple(dangling),
        digest_mismatch=digest_mismatch,
        errors=tuple(errors),
    )


def trace_provenance(graph: LineageGraph, target_id: str) -> ProvenanceChain:
    """Trace all upstream ancestors and root sources for ``target_id``."""
    nodes_by_id = {n.node_id: n for n in graph.nodes}
    if target_id not in nodes_by_id:
        raise ValueError(f"target_id not found in lineage graph: {target_id!r}")

    reverse_edges: dict[str, list[LineageEdge]] = {}
    for edge in graph.edges:
        reverse_edges.setdefault(edge.target_id, []).append(edge)

    visited: set[str] = {target_id}
    ancestors: set[str] = set()
    chain_edges: list[LineageEdge] = []
    q: deque[str] = deque([target_id])

    while q:
        curr = q.popleft()
        for edge in reverse_edges.get(curr, ()):
            chain_edges.append(edge)
            if edge.source_id not in visited:
                visited.add(edge.source_id)
                ancestors.add(edge.source_id)
                q.append(edge.source_id)

    sorted_ancestors = tuple(sorted(ancestors))
    sorted_edges = tuple(
        sorted(chain_edges, key=lambda e: (e.source_id, e.target_id, e.transform))
    )
    root_sources = tuple(
        sorted(
            nid
            for nid in (ancestors | {target_id})
            if not reverse_edges.get(nid)
        )
    )
    chain_digest = canonical_digest({
        "target_id": target_id,
        "ancestor_ids": list(sorted_ancestors),
        "root_source_ids": list(root_sources),
        "edges": [e.to_dict() for e in sorted_edges],
    })
    return ProvenanceChain(
        target_id=target_id,
        ancestor_ids=sorted_ancestors,
        root_source_ids=root_sources,
        edges=sorted_edges,
        chain_digest=chain_digest,
    )


def trace_recall_impact(
    graph: LineageGraph,
    *,
    source_id: str | None = None,
    patient_token: str | None = None,
) -> RecallImpactReport:
    """Compute forward impact of a recalled source batch or withdrawn patient token."""
    if bool(source_id) == bool(patient_token):
        raise ValueError("provide exactly one of source_id or patient_token")

    nodes_by_id = {n.node_id: n for n in graph.nodes}
    if source_id is not None:
        if source_id not in nodes_by_id:
            raise ValueError(f"source_id not found in lineage graph: {source_id!r}")
        trigger_kind = "source_recall"
        trigger_ref = source_id
        seeds = [source_id]
    else:
        token = str(patient_token or "").strip()
        if not token:
            raise ValueError("patient_token must be non-empty")
        trigger_kind = "consent_withdrawal"
        trigger_ref = token
        seeds = sorted(
            n.node_id for n in graph.nodes if token in n.patient_tokens
        )

    forward_adj: dict[str, list[str]] = {}
    for edge in graph.edges:
        forward_adj.setdefault(edge.source_id, []).append(edge.target_id)

    visited: set[str] = set(seeds)
    q: deque[str] = deque(seeds)
    while q:
        curr = q.popleft()
        for nxt in forward_adj.get(curr, ()):
            if nxt not in visited:
                visited.add(nxt)
                q.append(nxt)

    # For source_recall, affected excludes the seed source itself if desired, or includes downstream.
    # For consent_withdrawal, all matched + downstream nodes carry the patient's data.
    affected_ids = tuple(
        sorted(
            visited - ({source_id} if source_id is not None else set())
        )
    )
    by_type: dict[str, list[str]] = {}
    actions: list[dict[str, str]] = []
    for nid in affected_ids:
        node = nodes_by_id[nid]
        by_type.setdefault(node.node_type, []).append(nid)
        action = _RECALL_ACTION_BY_TYPE.get(node.node_type)
        if action:
            actions.append({
                "node_id": nid,
                "node_type": node.node_type,
                "action": action,
            })

    frozen_by_type = {k: tuple(sorted(v)) for k, v in sorted(by_type.items())}
    body = {
        "trigger_kind": trigger_kind,
        "trigger_ref": trigger_ref,
        "seed_node_ids": list(seeds),
        "affected_node_ids": list(affected_ids),
        "affected_by_type": {k: list(v) for k, v in frozen_by_type.items()},
        "recommended_actions": actions,
        "rules_version": DATASET_LINEAGE_RULES_VERSION,
    }
    return RecallImpactReport(
        trigger_kind=trigger_kind,
        trigger_ref=trigger_ref,
        seed_node_ids=tuple(seeds),
        affected_node_ids=affected_ids,
        affected_by_type=frozen_by_type,
        recommended_actions=tuple(actions),
        report_digest=canonical_digest(body),
    )


__all__ = [
    "DATASET_LINEAGE_RULES_VERSION",
    "LineageEdge",
    "LineageGraph",
    "LineageNode",
    "LineageVerificationReport",
    "ProvenanceChain",
    "RecallImpactReport",
    "SUPPORTED_NODE_TYPES",
    "build_lineage_graph",
    "trace_provenance",
    "trace_recall_impact",
    "verify_lineage_graph",
]
