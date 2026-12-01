"""format_record: conversion counts, datetime targets and the two record profiles."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from unicare_align import (
    DATETIME_TARGETS,
    RECORD_FORMAT_PROFILES,
    FormatResult,
    format_record,
    normalize_boolean,
    normalize_gender,
    parse_datetime,
    render_datetime,
    standardize_record,
)

V1, V2 = "unicareos-iso8601-v1", "iso8601-v2"
RECORD = {"date": "2026/03/17", "created_at": "2026-03-17T08:30:00+08:00", "updated_at": "bad",
          "active": "是", "deleted": None, "enabled": "maybe", "gender": " M ", "sex": "F", "note": "kept"}


def test_profiles_targets_and_validation():
    assert RECORD_FORMAT_PROFILES == (V1, V2)
    assert DATETIME_TARGETS == ("iso8601", "iso_date", "iso_time", "unix_timestamp")
    with pytest.raises(ValueError, match="format_profile"):
        format_record({}, format_profile="portable-v1")
    with pytest.raises(ValueError, match="datetime target"):
        format_record({}, datetime_target="rfc2822")


@pytest.mark.parametrize("profile", [V1, V2])
def test_counts_what_was_normalized(profile):
    result = format_record(RECORD, format_profile=profile)
    assert isinstance(result, FormatResult)
    assert result.conversions == {"datetime": 2, "boolean": 1, "enum": 1}
    assert result.record["active"] is True and result.record["gender"] == "male"
    assert result.record["sex"] == "F", "gender takes precedence; sex is left as it is"
    assert result.record["updated_at"] == "bad" and result.record["enabled"] == "maybe"
    assert result.record["note"] == "kept" and RECORD["date"] == "2026/03/17"


@pytest.mark.parametrize("profile", [V1, V2])
def test_iso8601_record_output_matches_standardize_record(profile):
    assert format_record(RECORD, format_profile=profile).record == standardize_record(RECORD, format_profile=profile)


def test_v1_reproduces_the_legacy_suffix_and_v2_corrects_it():
    record = {"date": "2026-03-17T08:30:00+08:00", "datetime": "2026-03-17T00:30:00+00:00", "timestamp": "2026-03-17"}
    assert format_record(record, format_profile=V1).record == {
        "date": "2026-03-17T08:30:00+08:00Z", "datetime": "2026-03-17T00:30:00+00:00Z",
        "timestamp": "2026-03-17T00:00:00Z"}
    assert format_record(record, format_profile=V2).record == {
        "date": "2026-03-17T08:30:00+08:00", "datetime": "2026-03-17T00:30:00Z", "timestamp": "2026-03-17T00:00:00"}


@pytest.mark.parametrize("profile", [V1, V2])
def test_date_and_time_targets(profile):
    record = {"date": "2026-03-17T08:30:05+08:00"}
    assert format_record(record, format_profile=profile, datetime_target="iso_date").record["date"] == "2026-03-17"
    assert format_record(record, format_profile=profile, datetime_target="iso_time").record["date"] == "08:30:05"


def test_unix_timestamp_of_an_aware_value_is_exact_in_both_profiles():
    record = {"date": "2026-03-17T08:30:00+08:00"}
    for profile in (V1, V2):
        assert format_record(record, format_profile=profile, datetime_target="unix_timestamp").record["date"] == \
            str(int(datetime(2026, 3, 17, 0, 30, tzinfo=timezone.utc).timestamp()))


def test_v2_does_not_invent_a_timezone_for_a_naive_unix_timestamp():
    result = format_record({"date": "2026-03-17", "birth_date": "2026-03-17T00:00:00Z"}, format_profile=V2,
                           datetime_target="unix_timestamp")
    assert result.record["date"] == "2026-03-17"
    assert result.record["birth_date"] == "1773705600"
    assert result.conversions == {"datetime": 1}
    naive = datetime(2026, 3, 17)
    assert render_datetime(naive, target="unix_timestamp", format_profile=V2) is None
    assert render_datetime(naive, target="unix_timestamp", format_profile=V1) == str(int(naive.timestamp()))


def test_helpers():
    assert parse_datetime(" 2026/03/17 ") == datetime(2026, 3, 17)
    assert parse_datetime("2026-03-17T08:30:00Z").utcoffset() == timedelta(0)
    assert parse_datetime(20260317) is None and parse_datetime("") is None and parse_datetime("17.03.2026") is None
    assert [normalize_boolean(v) for v in (True, "Y", " 否 ", 0, None, "maybe")] == [True, True, False, False, None, None]
    assert [normalize_gender(v) for v in ("男性", " F ", "U", "x", "", None, 1)] == \
        ["male", "female", "other", None, None, None, None]
