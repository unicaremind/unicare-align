"""Tests for v0.8.0 capabilities: deterministic EMPI linkage and leakage-free clinical timelines."""

from __future__ import annotations

import json
import pytest

from unicare_align import (
    LINKAGE_RULES_VERSION,
    TIMELINE_RULES_VERSION,
    LinkageConfig,
    LinkageFieldRule,
    build_patient_timelines,
    default_patient_linkage_config,
    extract_leakage_free_window,
    jaro_winkler_similarity,
    link_records,
)
from unicare_align.cli import main as cli_main


# ---------------------------------------------------------------------------
# 1. Deterministic EMPI Record Linkage
# ---------------------------------------------------------------------------


def test_jaro_winkler_properties():
    assert jaro_winkler_similarity("zhang san", "zhang san") == 1.0
    assert jaro_winkler_similarity("", "abc") == 0.0
    sim = jaro_winkler_similarity("martha", "marhta")
    assert 0.95 < sim < 0.97


def test_linkage_three_zones_veto_and_deterministic_clustering():
    records = [
        {
            "record_id": "HIS-1",
            "national_id": "110101198506150011",
            "patient_name": "Zhang San",
            "birth_date": "1985-06-15",
            "gender": "M",
            "phone": "138-0000-1111",
        },
        {
            "record_id": "LIS-1",
            "national_id": "110101198506150011",
            "patient_name": "Zhang San",
            "birth_date": "1985/06/15",
            "gender": "m",
            "phone": "13800001111",
        },
        {
            # Same block, similar name, missing national_id, different phone -> clerical review
            "record_id": "RIS-1",
            "national_id": None,
            "patient_name": "Zhang Shan",
            "birth_date": "1985-06-15",
            "gender": "M",
            "phone": "13999998888",
        },
        {
            # Same block & name but conflicting national_id -> must_match_if_present veto
            "record_id": "HIS-2",
            "national_id": "110101198506159999",
            "patient_name": "Zhang San",
            "birth_date": "1985-06-15",
            "gender": "M",
            "phone": "13800001111",
        },
    ]
    cfg = default_patient_linkage_config()
    report = link_records(records, cfg)
    assert report.rules_version == LINKAGE_RULES_VERSION
    assert report.record_count == 4
    assert len(report.matches) == 1
    assert report.matches[0].left_id == "HIS-1"
    assert report.matches[0].right_id == "LIS-1"
    assert report.record_to_cluster["HIS-1"] == report.record_to_cluster["LIS-1"]
    assert report.record_to_cluster["HIS-2"] != report.record_to_cluster["HIS-1"]
    assert len(report.clerical_reviews) >= 1

    # Order invariance: reversed input produces identical report_digest
    report_rev = link_records(list(reversed(records)), cfg)
    assert report_rev.report_digest == report.report_digest
    assert report_rev.record_to_cluster == report.record_to_cluster


def test_linkage_validation_errors():
    cfg = LinkageConfig(rules=(LinkageFieldRule("name", "exact"),))
    with pytest.raises(ValueError, match="duplicate record id"):
        link_records([{"record_id": "A", "name": "x"}, {"record_id": "A", "name": "x"}], cfg)


# ---------------------------------------------------------------------------
# 2. Clinical Timelines & Leakage-Free Windowing
# ---------------------------------------------------------------------------


def test_build_patient_timelines_episodes_and_dedup():
    events = [
        {"patient_id": "P1", "event_id": "E2", "event_type": "lab", "timestamp": "2026-11-02T08:00:00Z", "glucose": 6.2},
        {"patient_id": "P1", "event_id": "E1", "event_type": "admission", "timestamp": "2026-11-01T08:00:00+08:00"},
        # Exact duplicate of E2 -> deduplicated
        {"patient_id": "P1", "event_id": "E2", "event_type": "lab", "timestamp": "2026-11-02T08:00:00Z", "glucose": 6.2},
        # 10 days later -> Episode 2
        {"patient_id": "P1", "event_id": "E3", "event_type": "lab", "timestamp": "2026-11-12T08:00:00Z", "glucose": 5.4},
    ]
    timelines = build_patient_timelines(events, episode_gap_hours=72.0)
    tl = timelines["P1"]
    assert tl.rules_version == TIMELINE_RULES_VERSION
    assert len(tl.events) == 3
    assert [e.event_id for e in tl.events] == ["E1", "E2", "E3"]
    assert len(tl.episodes) == 2
    assert len(tl.episodes[0].events) == 2
    assert len(tl.episodes[1].events) == 1


def test_extract_leakage_free_window_excludes_future_events():
    events = [
        {"patient_id": "P1", "event_id": "PAST_OUT", "event_type": "lab", "timestamp": "2026-11-01T00:00:00Z"},
        {"patient_id": "P1", "event_id": "IN_1", "event_type": "lab", "timestamp": "2026-11-07T12:00:00Z"},
        {"patient_id": "P1", "event_id": "AT_IDX", "event_type": "index", "timestamp": "2026-11-08T12:00:00Z"},
        {"patient_id": "P1", "event_id": "FUTURE_LEAK", "event_type": "outcome", "timestamp": "2026-11-08T12:01:00Z"},
    ]
    tl = build_patient_timelines(events)["P1"]
    win = extract_leakage_free_window(tl, index_time="2026-11-08T12:00:00Z", lookback_hours=48.0)
    assert [e.event_id for e in win.events] == ["IN_1", "AT_IDX"]
    assert win.events[0].relative_hours == -24.0
    assert win.events[1].relative_hours == 0.0
    assert win.excluded_future_count == 1

    win_excl = extract_leakage_free_window(
        tl, index_time="2026-11-08T12:00:00Z", lookback_hours=48.0, include_index_time=False
    )
    assert [e.event_id for e in win_excl.events] == ["IN_1"]
    assert win_excl.excluded_future_count == 2


# ---------------------------------------------------------------------------
# 3. CLI link & timeline commands
# ---------------------------------------------------------------------------


def test_cli_link_and_timeline(tmp_path, capsys):
    rec_file = tmp_path / "patients.json"
    rec_file.write_text(json.dumps([
        {"record_id": "A", "patient_name": "Li Si", "birth_date": "1990-01-01", "gender": "F"},
        {"record_id": "B", "patient_name": "Li Si", "birth_date": "1990-01-01", "gender": "f"},
    ]), encoding="utf-8")
    assert cli_main(["link", str(rec_file)]) == 0
    link_out = json.loads(capsys.readouterr().out)
    assert link_out["cluster_count"] == 1

    ev_file = tmp_path / "events.json"
    ev_file.write_text(json.dumps([
        {"patient_id": "P1", "event_id": "E1", "event_type": "lab", "timestamp": "2026-11-08T08:00:00Z"},
    ]), encoding="utf-8")
    assert cli_main(["timeline", str(ev_file)]) == 0
    tl_out = json.loads(capsys.readouterr().out)
    assert tl_out["P1"]["event_count"] == 1
