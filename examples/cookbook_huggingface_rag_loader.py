"""Cookbook 3: Bridging unicare-align to HuggingFace Datasets & RAG Vector Stores.

Shows how to consume ``unicare-align``'s leakage-free ``patient_grouped_split``
and section-aware ``chunk_clinical_text`` inside downstream AI frameworks while
keeping ``unicare-align`` itself 100% zero-dependency.
"""

from __future__ import annotations

from unicare_align import (
    build_dataset_manifest,
    chunk_clinical_text,
    deidentify_text,
    patient_grouped_split,
)


def prepare_hf_and_rag_payloads():
    notes = [
        {"patient_id": "P001", "doc_id": "D1", "text": "主诉：口渴多饮3个月。患者姓名：张三，电话 13800001111。\n出院诊断：2型糖尿病。", "label": 1},
        {"patient_id": "P002", "doc_id": "D2", "text": "主诉：胸闷1周。患者姓名：李四，电话 13900002222。\n出院诊断：冠心病。", "label": 0},
        {"patient_id": "P003", "doc_id": "D3", "text": "主诉：头晕3天。患者姓名：王五。\n出院诊断：原发性高血压。", "label": 0},
    ]

    # 1. Patient-grouped leakage-free split (no patient spans train/val/test)
    split = patient_grouped_split(notes, group_field="patient_id", seed="hf-rag-v1")

    # 2. De-identify & chunk each split for RAG vector ingestion or HF DatasetDict
    rag_documents = []
    for split_name, rows in split.splits.items():
        for row in rows:
            clean = deidentify_text(row["text"])
            chunked = chunk_clinical_text(clean.redacted_text, source_record_id=row["doc_id"], max_chars=256)
            for c in chunked.chunks:
                rag_documents.append({
                    "id": c.chunk_id,
                    "split": split_name,
                    "section_type": c.section_type,
                    "text": c.text,
                    "metadata": {
                        "source_record_id": c.source_record_id,
                        "char_start": c.char_start,
                        "char_end": c.char_end,
                        "chunk_digest": c.chunk_digest,
                    },
                })

    manifest = build_dataset_manifest(
        notes,
        dataset_id="clinical-rag-demo",
        dataset_version="1.0.0",
        source_snapshot_refs=("snap://emr-notes-2026",),
        pipeline_version="unicare-align-1.4.0",
        split_result=split,
    )

    # Optional downstream HuggingFace Datasets integration (no runtime dependency here):
    #   from datasets import Dataset, DatasetDict
    #   ds = DatasetDict({k: Dataset.from_list(list(v)) for k, v in split.splits.items()})
    return {"manifest_digest": manifest.manifest_digest, "rag_chunks": len(rag_documents), "sample": rag_documents[:2]}


if __name__ == "__main__":
    import json
    print(json.dumps(prepare_hf_and_rag_payloads(), ensure_ascii=False, indent=2))
