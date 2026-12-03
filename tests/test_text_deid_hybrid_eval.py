"""Unit tests for hybrid NER PhiSpanDetector plugin protocol and PHI evaluation harness."""

from __future__ import annotations

import re
import pytest

from unicare_align import (
    DetectedSpan,
    GoldPhiSample,
    GoldPhiSpan,
    PhiSpanDetector,
    deidentify_text,
    evaluate_text_deid,
)


class _SimpleGazetteerNerDetector:
    """Zero-dep mock NER detector simulating Presidio / spaCy / Chinese NER spans."""

    def __init__(self, patterns: list[tuple[str, str, float]]) -> None:
        self._patterns = [(re.compile(p), etype, conf) for p, etype, conf in patterns]

    def detect(self, text: str) -> list[DetectedSpan]:
        out: list[DetectedSpan] = []
        for regex, etype, conf in self._patterns:
            for m in regex.finditer(text):
                out.append(
                    DetectedSpan(
                        entity_type=etype,
                        start=m.start(),
                        end=m.end(),
                        rule_id="mock_ner",
                        confidence=conf,
                    )
                )
        return out


def test_hybrid_ner_unions_with_deterministic_rules_and_respects_min_confidence():
    text = "患者张三于2026-11-01在协和医院心内科就诊，电话13812345678，住院号MRN998811。"
    ner = _SimpleGazetteerNerDetector([
        (r"张三", "NAME", 0.92),
        (r"协和医院", "ORGANIZATION", 0.88),
        (r"心内科", "DEPARTMENT", 0.45),  # low confidence
    ])
    assert isinstance(ner, PhiSpanDetector)

    # Rule-only misses unlabeled name & hospital
    rule_only = deidentify_text(text)
    assert "张三" in rule_only.redacted_text
    assert "协和医院" in rule_only.redacted_text
    assert "13812345678" not in rule_only.redacted_text
    assert "MRN998811" not in rule_only.redacted_text

    # Hybrid with min_confidence=0.75 catches NAME + ORGANIZATION while keeping all regex rules
    hybrid = deidentify_text(text, extra_detectors=[ner], min_confidence=0.75)
    assert "张三" not in hybrid.redacted_text
    assert "协和医院" not in hybrid.redacted_text
    assert "心内科" in hybrid.redacted_text  # filtered out by min_confidence=0.75
    assert "13812345678" not in hybrid.redacted_text
    assert "MRN998811" not in hybrid.redacted_text
    assert hybrid.entity_counts["NAME"] == 1
    assert hybrid.entity_counts["ORGANIZATION"] == 1
    assert hybrid.entity_counts["CN_MOBILE"] == 1
    assert hybrid.entity_counts["MRN"] == 1
    assert any(s.rule_id == "mock_ner" and s.confidence == 0.92 for s in hybrid.spans)


def test_hybrid_ner_hmac_mode_and_bounds_validation():
    text = "Dr. Alice Smith reviewed MRN: HOSP-445566."
    ner = _SimpleGazetteerNerDetector([(r"Alice Smith", "NAME", 0.95)])
    res = deidentify_text(
        text,
        mode="hmac",
        secret="test-secret-key-2026-long",
        tenant_id="hospital-1",
        extra_detectors=[ner],
    )
    assert "Alice Smith" not in res.redacted_text
    assert "HOSP-445566" not in res.redacted_text
    assert "[NAME:" in res.redacted_text
    assert "[MRN:" in res.redacted_text

    # Out-of-bounds external span fails closed
    class _BadDetector:
        def detect(self, _t: str):
            return [DetectedSpan(entity_type="NAME", start=0, end=999)]

    with pytest.raises(ValueError, match="exceeds text length"):
        deidentify_text(text, extra_detectors=[_BadDetector()])


def test_evaluate_text_deid_measures_precision_recall_f1_f2_gain():
    text1 = "患者李四，电话13900112233，于2026-10-12就诊于瑞金医院。"
    sample1 = GoldPhiSample(
        sample_id="cn-001",
        text=text1,
        gold_spans=(
            GoldPhiSpan("NAME", text1.index("李四"), text1.index("李四") + 2),
            GoldPhiSpan("CN_MOBILE", text1.index("13900112233"), text1.index("13900112233") + 11),
            GoldPhiSpan("DATE", text1.index("2026-10-12"), text1.index("2026-10-12") + 10),
            GoldPhiSpan("ORGANIZATION", text1.index("瑞金医院"), text1.index("瑞金医院") + 4),
        ),
    )

    # Rule-only gets 2/4 (mobile + date), misses unlabeled name + hospital
    rep_rule = evaluate_text_deid([sample1], match_mode="overlap", strict_entity_type=True)
    assert rep_rule.tp == 2
    assert rep_rule.fn == 2
    assert rep_rule.fp == 0
    assert rep_rule.recall == pytest.approx(0.5)
    assert rep_rule.precision == pytest.approx(1.0)
    assert rep_rule.f2 < 0.6

    # Hybrid NER catches all 4/4 -> Recall=1.0, F2=1.0
    ner = _SimpleGazetteerNerDetector([
        (r"李四", "NAME", 0.96),
        (r"瑞金医院", "ORGANIZATION", 0.91),
    ])
    rep_hybrid = evaluate_text_deid(
        [sample1],
        match_mode="exact",
        strict_entity_type=True,
        extra_detectors=[ner],
        min_confidence=0.8,
    )
    assert rep_hybrid.tp == 4
    assert rep_hybrid.fn == 0
    assert rep_hybrid.fp == 0
    assert rep_hybrid.precision == pytest.approx(1.0)
    assert rep_hybrid.recall == pytest.approx(1.0)
    assert rep_hybrid.f1 == pytest.approx(1.0)
    assert rep_hybrid.f2 == pytest.approx(1.0)
    assert rep_hybrid.report_digest
    # PHI-free auditability: raw patient name never appears in serialized report
    assert "李四" not in str(rep_hybrid.to_dict())
    assert "瑞金医院" not in str(rep_hybrid.to_dict())
