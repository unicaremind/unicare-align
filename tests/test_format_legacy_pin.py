"""Pin format_record profile unicareos-iso8601-v1 to the removed UniCareOS FormatMapper.

Corpus: the 528 records of UniCareOS scripts/verify_data_engine_formats.py plus 1,000
seeded multi-field records (seed 20261110), each formatted for the four datetime
targets (iso8601, iso_date, iso_time, unix_timestamp), with conversion counts. On
2026-11-10 the digest of the outcomes was computed from FormatMapper.format_record
and from this profile (identical), with the process timezone set to UTC because the
legacy unix_timestamp of a naive value uses local time. FormatMapper then moved to
unicare-align. A later change that drifts from the profile fails here.
"""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import os
import random
import time

import pytest

from unicare_align import format_record

SEED = 20261110
RANDOM_CASES = 1000
TARGETS = ("iso8601", "iso_date", "iso_time", "unix_timestamp")
# Computed from FormatMapper.format_record and from this profile on 2026-11-10 (identical).
PINNED_OUTCOME_DIGEST = "70007146dc989ec3754e00eadb34ee2ee63eb5f99a84504e70f5de1ffb1a88fa"

def cases():
    dates = [
        '2026-03-17', '03/17/2026', '2026/03/17', '17-03-2026', '20260317',
        20260317, '03-17-2026', '1/2/2026', '01/02/2026',
        '2024-02-29', '2026-02-29', '2026-13-01', '2026-03-32',
        '2026-03-17T08:30:00+08:00', '2026-03-17T00:30:00Z',
        '2026-03-17T00:30:00+00:00', '2026-03-17T00:30:00-05:30',
        '2026-03-17T00:30:00.123456Z', '2026-03-17T00:30:00',
        '2026-03-17T08:30:00+08:00Z', '2026-03-17trailing',
        ' 2026/03/17 ', '', ' ', None, False, 0, 1, 3.14, {}, [],
    ]
    for field in ("date", "datetime", "timestamp", "created_at", "updated_at", "birth_date"):
        for value in dates:
            yield {field: value, 'untouched': 'synthetic'}
    booleans = ['true', 'yes', 'y', '1', 't', 'on', 'enabled', '是', '真',
                'false', 'no', 'n', '0', 'f', 'off', 'disabled', '否', '假',
                True, False, 1, 0, 2, None, '', 'unknown', ' YES ', [], {}]
    for field in ("active", "enabled", "is_active", "is_enabled", "deleted"):
        for value in booleans:
            yield {field: value, 'untouched': 'synthetic'}
    genders = ['M', 'F', '男', '女性', 'unknown', ' U ', 'other', 'invalid', '', None, False, 0, 1]
    for gender in genders:
        yield {'gender': gender}
        yield {'sex': gender}
        for sex in genders:
            yield {'gender': gender, 'sex': sex}
    yield {'date': '2026/03/17', 'active': 'yes', 'gender': 'M', 'sex': 'F', 'unknown': [1, None]}
    yield {}


DATE_VALUES = ("2026-03-17", "03/17/2026", "2026/03/17", "17-03-2026", "20260317", 20260317, "2026-02-29",
               "2026-03-17T08:30:00+08:00", "2026-03-17T00:30:00Z", "2026-03-17T00:30:00", " 2026/03/17 ",
               "1999-12-31T23:59:59.5-05:30", "bad", "", None, 0)
BOOL_VALUES = ("yes", "否", " TRUE ", "off", True, False, 1, 0, 2, None, "", "maybe")
GENDER_VALUES = ("M", "女", " U ", "x", "", None, 0)


def random_cases(rng: random.Random):
    fields = ("date", "datetime", "timestamp", "created_at", "updated_at", "birth_date")
    flags = ("active", "enabled", "is_active", "is_enabled", "deleted")
    for _ in range(RANDOM_CASES):
        record = {f: rng.choice(DATE_VALUES) for f in rng.sample(fields, rng.randint(0, 4))}
        record.update({f: rng.choice(BOOL_VALUES) for f in rng.sample(flags, rng.randint(0, 3))})
        for f in rng.sample(("gender", "sex"), rng.randint(0, 2)):
            record[f] = rng.choice(GENDER_VALUES)
        record["note"] = "kept"
        yield record


@contextmanager
def utc_local_time():
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset to pin the local timezone")
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def align_format(record, target):
    result = format_record(record, format_profile="unicareos-iso8601-v1", datetime_target=target)
    return result.record, result.conversions


def _call(fn, *args):
    try:
        return ["ok", list(fn(*args))]
    except Exception as exc:  # noqa: BLE001 — exception types were compared too
        return ["raise", type(exc).__name__]


def corpus():
    return list(cases()) + list(random_cases(random.Random(SEED)))


def outcome_digest(fmt=align_format) -> tuple[int, str]:
    records = corpus()
    with utc_local_time():
        outcomes = [_call(fmt, record, target) for record in records for target in TARGETS]
    payload = json.dumps(outcomes, ensure_ascii=True, default=str)
    return len(records), sha256(payload.encode()).hexdigest()


def test_outcomes_match_the_pinned_legacy_equivalent():
    count, digest = outcome_digest()
    assert count == 1528
    assert digest == PINNED_OUTCOME_DIGEST
