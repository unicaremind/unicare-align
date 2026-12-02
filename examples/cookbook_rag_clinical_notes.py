"""End-to-end Cookbook 1: Clinical Free-Text RAG Preparation Pipeline.

Demonstrates a complete, zero-dependency, auditable pipeline for preparing
Chinese/English clinical notes and CDA discharge summaries for RAG indexing:
  1. Parse CDA XML safely (XXE-protected) -> extract narrative sections
  2. Deterministically redact PII/PHI spans (CN ID checksum, mobile, MRN, name)
  3. Split into section-aware, provenance-anchored chunks for vector indexing
"""

from __future__ import annotations

import json

from unicare_align import (
    chunk_clinical_text,
    deidentify_text,
    parse_cda_xml,
)

SAMPLE_DISCHARGE_CDA = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <id extension="EMR-2026-8801"/>
  <title>出院小结</title>
  <effectiveTime value="20261108"/>
  <recordTarget>
    <patientRole>
      <id extension="P8801"/>
      <patient>
        <name>张三</name>
        <administrativeGenderCode code="1" displayName="男"/>
        <birthTime value="19850615"/>
      </patient>
    </patientRole>
  </recordTarget>
  <component>
    <structuredBody>
      <component>
        <section>
          <title>主诉</title>
          <text>患者姓名：张三，住院号：ZY20261108，反复口渴、多饮3个月。身份证 11010519491231002X，手机 13812345678。</text>
        </section>
      </component>
      <component>
        <section>
          <title>辅助检查</title>
          <text>空腹血糖 7.8 mmol/L，HbA1c 7.4%，肌酐 82 umol/L。检验流水号 110105194912310029。</text>
        </section>
      </component>
      <component>
        <section>
          <title>出院诊断</title>
          <text>2型糖尿病。</text>
        </section>
      </component>
    </structuredBody>
  </component>
</ClinicalDocument>
"""


def run_rag_cookbook() -> dict:
    doc = parse_cda_xml(SAMPLE_DISCHARGE_CDA)
    combined_text = "\n".join(f"{sec.title}：{sec.text}" for sec in doc.sections)
    deid = deidentify_text(
        combined_text,
        mode="hmac",
        secret="cookbook-tenant-secret-2026",
        tenant_id="hosp-demo",
        custom_terms=(doc.patient.get("name", ""),),
    )
    chunked = chunk_clinical_text(
        deid.redacted_text,
        source_record_id=doc.document_id,
        max_chars=120,
        overlap_chars=24,
    )
    return {
        "document_id": doc.document_id,
        "redacted_entities": dict(deid.entity_counts),
        "chunk_count": len(chunked.chunks),
        "chunks": [c.to_dict() for c in chunked.chunks],
        "result_digest": chunked.result_digest,
    }


if __name__ == "__main__":
    print(json.dumps(run_rag_cookbook(), ensure_ascii=False, indent=2))
