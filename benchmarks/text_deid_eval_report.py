"""Bilingual (CN + EN) Clinical Text De-ID Benchmark: Rule-Only vs. Hybrid NER.

Demonstrates ``unicare_align.evaluate_text_deid`` computing Precision, Recall,
F1, and recall-weighted F2 on realistic Chinese & English clinical notes with
zero runtime dependencies.

Usage:
    python benchmarks/text_deid_eval_report.py
"""

from __future__ import annotations

import json
import re

from unicare_align import (
    DetectedSpan,
    GoldPhiSample,
    GoldPhiSpan,
    evaluate_text_deid,
)


class _DemoClinicalNer:
    """Lightweight deterministic NER stand-in for Presidio / Chinese medical NER."""

    _PATTERNS = (
        (re.compile(r"张伟|李敏|王芳|Alice\s+Johnson|Dr\.\s+Robert\s+Chen"), "NAME", 0.93),
        (re.compile(r"北京协和医院|上海瑞金医院|Massachusetts General Hospital"), "ORGANIZATION", 0.89),
        (re.compile(r"北京市东城区帅府园1号|Boston,\s*MA"), "LOCATION", 0.86),
    )

    def detect(self, text: str) -> list[DetectedSpan]:
        spans: list[DetectedSpan] = []
        for regex, etype, conf in self._PATTERNS:
            for m in regex.finditer(text):
                spans.append(
                    DetectedSpan(
                        entity_type=etype,
                        start=m.start(),
                        end=m.end(),
                        rule_id="demo_ner",
                        confidence=conf,
                    )
                )
        return spans


def _build_samples() -> list[GoldPhiSample]:
    s1 = "患者张伟，住院号MRN2026001，电话13812345678，于2026-11-01入住北京协和医院，住址北京市东城区帅府园1号。"
    s2 = "Patient Alice Johnson (MRN: HOSP-8821) was seen at Massachusetts General Hospital on 2026-10-15 by Dr. Robert Chen, SSN 123-45-6789, Boston, MA."
    return [
        GoldPhiSample(
            sample_id="cn-emr-01",
            text=s1,
            gold_spans=(
                GoldPhiSpan("NAME", s1.index("张伟"), s1.index("张伟") + 2),
                GoldPhiSpan("MRN", s1.index("MRN2026001"), s1.index("MRN2026001") + 10),
                GoldPhiSpan("CN_MOBILE", s1.index("13812345678"), s1.index("13812345678") + 11),
                GoldPhiSpan("DATE", s1.index("2026-11-01"), s1.index("2026-11-01") + 10),
                GoldPhiSpan("ORGANIZATION", s1.index("北京协和医院"), s1.index("北京协和医院") + 6),
                GoldPhiSpan("LOCATION", s1.index("北京市东城区帅府园1号"), s1.index("北京市东城区帅府园1号") + 11),
            ),
        ),
        GoldPhiSample(
            sample_id="en-emr-01",
            text=s2,
            gold_spans=(
                GoldPhiSpan("NAME", s2.index("Alice Johnson"), s2.index("Alice Johnson") + 13),
                GoldPhiSpan("MRN", s2.index("HOSP-8821"), s2.index("HOSP-8821") + 9),
                GoldPhiSpan("ORGANIZATION", s2.index("Massachusetts General Hospital"), s2.index("Massachusetts General Hospital") + 30),
                GoldPhiSpan("DATE", s2.index("2026-10-15"), s2.index("2026-10-15") + 10),
                GoldPhiSpan("NAME", s2.index("Dr. Robert Chen"), s2.index("Dr. Robert Chen") + 15),
                GoldPhiSpan("US_SSN", s2.index("123-45-6789"), s2.index("123-45-6789") + 11),
                GoldPhiSpan("LOCATION", s2.index("Boston, MA"), s2.index("Boston, MA") + 10),
            ),
        ),
    ]


def main() -> None:
    samples = _build_samples()
    rule_only = evaluate_text_deid(samples, match_mode="exact", strict_entity_type=True)
    hybrid = evaluate_text_deid(
        samples,
        match_mode="exact",
        strict_entity_type=True,
        extra_detectors=[_DemoClinicalNer()],
        min_confidence=0.80,
    )
    print(json.dumps({
        "rule_only": rule_only.to_dict(),
        "hybrid_rule_plus_ner": hybrid.to_dict(),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
