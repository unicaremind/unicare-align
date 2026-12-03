"""Unit tests for cross-job dataset lineage DAG, provenance audit, and recall impact tracer."""

from __future__ import annotations

import pytest

from unicare_align import (
    LineageEdge,
    LineageGraph,
    LineageNode,
    build_lineage_graph,
    trace_provenance,
    trace_recall_impact,
    verify_lineage_graph,
)


def _build_clinical_ai_dag() -> LineageGraph:
    nodes = [
        LineageNode("src-his-202611", "source", "sha256:src1", patient_tokens=("tok_p1", "tok_p2")),
        LineageNode("src-pacs-202611", "source", "sha256:src2", patient_tokens=("tok_p2",)),
        LineageNode("deid-batch-01", "deid_batch", "sha256:deid1", rules_version="deid-0.1.0"),
        LineageNode("omop-v54-01", "omop", "sha256:omop1", rules_version="omop-cdm-5.4-0.1.0"),
        LineageNode("cohort-t2dm", "cohort", "sha256:coh1", rules_version="cohort-0.1.0"),
        LineageNode("rag-index-emr", "rag_index", "sha256:rag1", rules_version="chunking-0.1.0"),
        LineageNode("ds-manifest-v1", "dataset_manifest", "sha256:man1", rules_version="split-0.1.0"),
        LineageNode("mm-pkg-v1", "multimodal_package", "sha256:mm1", rules_version="multimodal-0.1.0"),
        LineageNode("model-cardio-v1", "model_run", "sha256:mod1"),
    ]
    edges = [
        LineageEdge("src-his-202611", "deid-batch-01", "deidentify_batch", policy_ref="pipl-clinical"),
        LineageEdge("deid-batch-01", "omop-v54-01", "fhir_to_omop"),
        LineageEdge("omop-v54-01", "cohort-t2dm", "build_cohort"),
        LineageEdge("cohort-t2dm", "ds-manifest-v1", "build_dataset_manifest"),
        LineageEdge("deid-batch-01", "rag-index-emr", "chunk_clinical_text"),
        LineageEdge("src-pacs-202611", "mm-pkg-v1", "run_multimodal_deid_pipeline", policy_ref="dicom-basic-profile"),
        LineageEdge("ds-manifest-v1", "model-cardio-v1", "train_model"),
        LineageEdge("mm-pkg-v1", "model-cardio-v1", "train_model"),
    ]
    return build_lineage_graph(nodes, edges, graph_id="hospital-a-lineage")


def test_verify_lineage_graph_roundtrip_and_tamper_detection():
    graph = _build_clinical_ai_dag()
    rep = verify_lineage_graph(graph)
    assert rep.valid is True
    assert rep.cycle_detected is False
    assert rep.dangling_edges == ()
    assert rep.digest_mismatch is False

    # JSON round-trip preserves digest
    restored = LineageGraph.from_dict(graph.to_dict())
    assert restored.graph_digest == graph.graph_digest
    assert verify_lineage_graph(restored).valid is True

    # Tampered digest fails verification
    tampered = LineageGraph(
        graph_id=graph.graph_id,
        nodes=graph.nodes,
        edges=graph.edges,
        graph_digest="sha256:tampered",
    )
    rep_tampered = verify_lineage_graph(tampered)
    assert rep_tampered.valid is False
    assert rep_tampered.digest_mismatch is True

    # Cycle detection
    cyclic = build_lineage_graph(
        [
            LineageNode("a", "source", "d1"),
            LineageNode("b", "cohort", "d2"),
        ],
        [
            LineageEdge("a", "b", "step1"),
            LineageEdge("b", "a", "step2"),
        ],
    )
    rep_cyc = verify_lineage_graph(cyclic)
    assert rep_cyc.valid is False
    assert rep_cyc.cycle_detected is True


def test_trace_provenance_reaches_all_upstream_sources():
    graph = _build_clinical_ai_dag()
    chain = trace_provenance(graph, "model-cardio-v1")
    assert set(chain.root_source_ids) == {"src-his-202611", "src-pacs-202611"}
    assert "deid-batch-01" in chain.ancestor_ids
    assert "ds-manifest-v1" in chain.ancestor_ids
    assert "mm-pkg-v1" in chain.ancestor_ids
    assert "rag-index-emr" not in chain.ancestor_ids
    assert chain.chain_digest


def test_trace_recall_impact_for_consent_withdrawal_and_source_recall():
    graph = _build_clinical_ai_dag()

    # Patient tok_p1 is only in src-his-202611 -> impacts deid, omop, cohort, rag, manifest, model (NOT mm-pkg-v1)
    wd_p1 = trace_recall_impact(graph, patient_token="tok_p1")
    assert wd_p1.trigger_kind == "consent_withdrawal"
    assert "rag-index-emr" in wd_p1.affected_node_ids
    assert "ds-manifest-v1" in wd_p1.affected_node_ids
    assert "model-cardio-v1" in wd_p1.affected_node_ids
    assert "mm-pkg-v1" not in wd_p1.affected_node_ids
    actions = {a["node_id"]: a["action"] for a in wd_p1.recommended_actions}
    assert actions["rag-index-emr"] == "purge_and_reindex_rag_vectors"
    assert actions["model-cardio-v1"] == "quarantine_and_retrain_model"

    # Source recall of src-pacs-202611 -> impacts ONLY mm-pkg-v1 and model-cardio-v1
    recall_pacs = trace_recall_impact(graph, source_id="src-pacs-202611")
    assert recall_pacs.affected_node_ids == ("mm-pkg-v1", "model-cardio-v1")
    assert recall_pacs.report_digest

    with pytest.raises(ValueError, match="provide exactly one"):
        trace_recall_impact(graph)
