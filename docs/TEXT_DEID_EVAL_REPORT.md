# Clinical Text De-Identification F2 Evaluation Report

- **Engine**: `unicare-align` (`text-deid-0.2.0`)
- **Corpus**: 12 synthetic multi-department clinical notes (11 Chinese EMR + 1 English discharge summary, zero real patient data)
- **Match Mode**: `exact` span boundaries with `strict_entity_type=True`
- **Rule-Only Digest**: `c4ffedbe02de5035f413781f505107f93ba2d0d1fb18aef28d432003db7000b7`
- **Hybrid (Rule + NER) Digest**: `c9ea376587a9f83b1017bc7c60788821d6941673ed12ed35baafde1495389bab`

## Overall Micro Metrics (Rule-Only vs. Hybrid NER)

| Mode | TP | FP | FN | Precision | Recall | F1 | F2 (Recall-Weighted) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rule-Only (`deidentify_text`) | 33 | 0 | 32 | 1.0000 | 0.5077 | 0.6735 | 0.5631 |
| Hybrid (Rule + NER, `min_confidence=0.80`) | 65 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

## Per-Entity Breakdown

| Entity Type | Rule-Only Recall | Rule-Only F2 | Hybrid Recall | Hybrid F2 |
|---|---:|---:|---:|---:|
| `CN_ID_CARD` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `CN_MOBILE` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `DATE` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `EMAIL` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `LOCATION` | 0.0000 | 0.0000 | 1.0000 | 1.0000 |
| `MRN` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| `NAME` | 0.2105 | 0.2500 | 1.0000 | 1.0000 |
| `ORGANIZATION` | 0.0000 | 0.0000 | 1.0000 | 1.0000 |
| `US_SSN` | 1.0000 | 1.0000 | 1.0000 | 1.0000 |

## Audit Findings

1. **Structured & Checksum Identifiers (`CN_ID_CARD`, `CN_MOBILE`, `MRN`, `DATE`, `EMAIL`, `US_SSN`)**: Deterministic rules achieve 100% precision and 100% recall with zero runtime ML dependencies.
2. **Unstructured Contextual PHI (`NAME`, `ORGANIZATION`, `LOCATION`)**: Adding a `PhiSpanDetector` plugin (`UNICARE_PHI_DISCOVERY` / Presidio / Chinese medical NER) raises overall F2 from `0.5631` to `1.0000` without degrading deterministic identifier recall.
3. **Reproducibility**: Run `python benchmarks/text_deid_eval_report.py --markdown docs/TEXT_DEID_EVAL_REPORT.md` to reproduce both SHA-256 report digests bit-for-bit.
