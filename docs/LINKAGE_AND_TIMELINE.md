# Deterministic Record Linkage (EMPI) & Leakage-Free Clinical Timelines

## 1. Record Linkage (`unicare_align.linkage`)

`unicare_align.linkage` resolves duplicate patient records across HIS, LIS,
RIS, and follow-up feeds using:

- **Blocking keys** (e.g. `birth_date` + `gender`) to bound candidate pairs.
- **Weighted field comparators** (`exact`, `casefold_trim`, `digits_only`,
  `date_iso`, `jaro_winkler`, `token_jaccard`) with optional veto flags
  (`must_match_if_present=True`).
- **Three-zone governance**: `MATCH` (auto-merged via Union-Find),
  `CLERICAL_REVIEW` (routed for human review), and `NON_MATCH`.
- **Content-addressed cluster IDs** (`empi-<sha256[:16]>`) and auditable
  `LinkageReport.report_digest`.

```python
from unicare_align import default_patient_linkage_config, link_records

report = link_records(records, default_patient_linkage_config())
print(report.clusters, report.clerical_reviews)
```

## 2. Leakage-Free Clinical Timelines (`unicare_align.timeline`)

`unicare_align.timeline` turns raw heterogeneous events into chronologically
ordered patient timelines, groups events into episodes using `episode_gap_hours`,
and slices strictly bounded lookback windows before a prediction `index_time`
so future events cannot leak into clinical AI features:

```python
from unicare_align import build_patient_timelines, extract_leakage_free_window

timelines = build_patient_timelines(events, episode_gap_hours=72.0)
window = extract_leakage_free_window(
    timelines["P001"],
    index_time="2026-11-08T12:00:00Z",
    lookback_hours=48.0,
)
assert window.excluded_future_count >= 0
```
