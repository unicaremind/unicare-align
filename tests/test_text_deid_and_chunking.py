"""Unit tests for clinical free-text de-identification and section-aware chunking."""

from __future__ import annotations

import json

from unicare_align import (
    CHUNKING_RULES_VERSION,
    TEXT_DEID_RULES_VERSION,
    chunk_clinical_text,
    deidentify_text,
    is_valid_cn_id_card,
)
from unicare_align.cli import main as cli_main


def test_cn_id_card_checksum_validation():
    # Valid GB 11643-1999 checksum: 11010519491231002X
    assert is_valid_cn_id_card("11010519491231002X") is True
    assert is_valid_cn_id_card("11010519491231002x") is True
    # Invalid check digit (e.g. random 18-digit order number) -> False
    assert is_valid_cn_id_card("110105194912310029") is False
    assert is_valid_cn_id_card("123456789012345678") is False


def test_deidentify_text_placeholder_and_zero_false_positive_order_no():
    note = (
        "患者姓名：张三，住院号：ZY20261108，身份证号 11010519491231002X，"
        "联系电话 13812345678，邮箱 zhangsan@example.com，入院日期 2026年11月08日。"
        "检验单流水号 110105194912310029（非身份证）应保留。主治医师李医生查房。"
    )
    res = deidentify_text(note, custom_terms=("李医生",))
    assert res.rules_version == TEXT_DEID_RULES_VERSION
    assert "张三" not in res.redacted_text
    assert "ZY20261108" not in res.redacted_text
    assert "11010519491231002X" not in res.redacted_text
    assert "13812345678" not in res.redacted_text
    assert "zhangsan@example.com" not in res.redacted_text
    assert "2026年11月08日" not in res.redacted_text
    assert "李医生" not in res.redacted_text
    # Non-checksum 18-digit lab order number is preserved!
    assert "110105194912310029" in res.redacted_text
    # Clinical labels preserved
    assert "患者姓名：[NAME]" in res.redacted_text
    assert "住院号：[MRN]" in res.redacted_text
    # Receipt spans never contain raw PHI
    receipt_json = json.dumps(res.to_dict(), ensure_ascii=False)
    assert "11010519491231002X" not in receipt_json
    assert "13812345678" not in receipt_json


def test_deidentify_text_hmac_mode_coreference_and_determinism():
    text = "联系电话 13812345678，复诊回访仍联系 13812345678。"
    r1 = deidentify_text(text, mode="hmac", secret="tenant-secret-key-2026", tenant_id="hosp-1")
    r2 = deidentify_text(text, mode="hmac", secret="tenant-secret-key-2026", tenant_id="hosp-1")
    assert r1.redacted_text == r2.redacted_text
    assert len(r1.spans) == 2
    # Same phone produces identical HMAC token for cross-note coreference
    assert r1.spans[0].replacement == r1.spans[1].replacement
    assert r1.spans[0].replacement.startswith("[CN_MOBILE:")


def test_chunk_clinical_text_sections_and_provenance():
    note = (
        "主诉：反复口渴、多饮3个月。\n"
        "现病史：患者3个月前无明显诱因出现口渴、多饮，测空腹血糖 7.8 mmol/L。"
        "否认高血压病史。否认冠心病史。近1周乏力加重，遂来我院就诊。\n"
        "辅助检查：HbA1c 7.4%，空腹血糖 7.8 mmol/L，肌酐 82 umol/L。\n"
        "出院诊断：2型糖尿病。\n"
        "出院医嘱：二甲双胍 500mg bid 口服，餐中服用，1个月后复查。"
    )
    res = chunk_clinical_text(note, source_record_id="EMR-2026-001", max_chars=80, overlap_chars=20)
    assert res.rules_version == CHUNKING_RULES_VERSION
    assert res.source_record_id == "EMR-2026-001"
    sec_types = [c.section_type for c in res.chunks]
    assert "chief_complaint" in sec_types
    assert "hpi" in sec_types
    assert "labs_imaging" in sec_types
    assert "diagnosis" in sec_types
    assert "plan_medications" in sec_types
    # Every chunk has valid offsets and deterministic chunk_id
    for c in res.chunks:
        assert c.chunk_id.startswith("chk-")
        assert 0 <= c.char_start < c.char_end <= len(note)
    # Deterministic replay
    res2 = chunk_clinical_text(note, source_record_id="EMR-2026-001", max_chars=80, overlap_chars=20)
    assert res2.result_digest == res.result_digest


def test_cli_deid_text_and_chunk_text(tmp_path, capsys):
    p = tmp_path / "note.txt"
    p.write_text("主诉：发热2天。\n患者姓名：王五，电话 13900001111。", encoding="utf-8")

    assert cli_main(["deid-text", str(p)]) == 0
    deid_out = json.loads(capsys.readouterr().out)
    assert "王五" not in deid_out["redacted_text"]
    assert "13900001111" not in deid_out["redacted_text"]

    assert cli_main(["chunk-text", str(p), "--record-id", "DOC-1"]) == 0
    chunk_out = json.loads(capsys.readouterr().out)
    assert chunk_out["chunk_count"] >= 1
    assert chunk_out["chunks"][0]["section_type"] == "chief_complaint"
