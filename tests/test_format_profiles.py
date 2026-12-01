from functools import partial

import pytest

from unicare_align import (
    DataEngine, FieldSpec, Pipeline, PipelineStage, Snapshot,
    batch_standardization_from_dict, batch_standardization_to_dict,
    standardize_batch, standardize_record, standardize_records,
)


@pytest.mark.parametrize('value,expected', [
    ('2026/03/17', '2026-03-17T00:00:00'),
    (20260317, '2026-03-17T00:00:00'),
    ('03-17-2026', '03-17-2026'),
    ('2024-02-29', '2024-02-29T00:00:00'),
    ('2026-02-29', '2026-02-29'),
    ('2026-03-17T08:30:00+08:00', '2026-03-17T08:30:00+08:00'),
    ('2026-03-17T08:30:00-05:30', '2026-03-17T08:30:00-05:30'),
    ('2026-03-17T00:30:00Z', '2026-03-17T00:30:00Z'),
    ('2026-03-17T00:30:00+00:00', '2026-03-17T00:30:00Z'),
    ('2026-03-17T00:30:00.123456Z', '2026-03-17T00:30:00.123456Z'),
    ('2026-03-17T00:30:00', '2026-03-17T00:30:00'),
    ('2026-03-17T08:30:00+08:00Z', '2026-03-17T08:30:00+08:00Z'),
    ('', ''), (None, None), (False, False), ('not-a-date', 'not-a-date'),
])
def test_corrected_profile_preserves_timezone_and_is_idempotent(value, expected):
    result = standardize_record({'date': value}, format_profile='iso8601-v2')
    assert result == {'date': expected}
    assert standardize_record(result, format_profile='iso8601-v2') == result


@pytest.mark.parametrize('profile', ['unicareos-iso8601-v1', 'iso8601-v2'])
def test_gender_precedence_preserves_unselected_sex(profile):
    assert standardize_record({'gender': 'M', 'sex': 'F'}, format_profile=profile) == {'gender': 'male', 'sex': 'F'}
    assert standardize_record({'gender': None, 'sex': 'F'}, format_profile=profile) == {'gender': None, 'sex': 'F'}
    assert standardize_record({'sex': 'F'}, format_profile=profile) == {'sex': 'female'}


def test_default_replay_behavior_is_frozen():
    record = {'date': '2026/03/17', 'birth_date': 20260317, 'gender': 'M', 'sex': 'F',
              'timestamp': '2026-03-17T08:30:00+08:00'}
    # v1.0.0 default is iso8601-v2; portable-v1 remains frozen when requested explicitly
    assert standardize_record(record) == standardize_record(record, format_profile='iso8601-v2')
    assert standardize_record(record, format_profile='portable-v1') == {
        'date': '2026/03/17', 'birth_date': 20260317, 'gender': 'male', 'sex': 'female',
        'timestamp': '2026-03-17T08:30:00+08:00Z',
    }
    assert standardize_record({'date': '03-17-2026'}, format_profile='portable-v1') == {'date': '2026-03-17T00:00:00Z'}


def test_compatibility_profile_intentionally_reproduces_legacy_suffix():
    assert standardize_record({'date': '2026/03/17'}, format_profile='unicareos-iso8601-v1') == {'date': '2026-03-17T00:00:00Z'}
    assert standardize_record({'date': '2026-03-17T08:30:00+08:00'}, format_profile='unicareos-iso8601-v1') == {'date': '2026-03-17T08:30:00+08:00Z'}


@pytest.mark.parametrize('profile,version', [
    ('portable-v1', 'format-units-0.1.0'),
    ('unicareos-iso8601-v1', 'format-units-legacy-0.1.0'),
    ('iso8601-v2', 'format-units-0.2.0'),
])
def test_batch_binds_selected_rules_and_preserves_rejections(profile, version):
    result = standardize_batch([{'id': 'a', 'date': '2026/03/17'}, {'date': 'unknown'}],
        profile=(FieldSpec('id', required=True),), format_profile=profile)
    assert result.rules_version == version
    assert result.status == 'partial'
    assert result.rejected_records[0].record == {'date': 'unknown'}
    assert batch_standardization_from_dict(batch_standardization_to_dict(result)) == result


@pytest.mark.parametrize('profile', ['unknown', '', None, []])
def test_unknown_profile_rejected_even_with_no_records(profile):
    for operation, data in [(standardize_record, {}), (standardize_records, []), (standardize_batch, [])]:
        with pytest.raises(ValueError, match='format_profile'):
            operation(data, format_profile=profile)


def test_rule_change_does_not_reuse_bound_processing_replay_key():
    snapshot = Snapshot('synthetic://formats', [{'date': '2026/03/17'}])
    results = []
    for profile in ('portable-v1', 'unicareos-iso8601-v1', 'iso8601-v2'):
        results.append(DataEngine().process(snapshot, Pipeline(
            f'formats:{profile}', (PipelineStage('format', partial(standardize_records, format_profile=profile)),)),
            configuration={'format_profile': profile}))
    assert len({result.replay_key for result in results}) == 3
    assert len({str(result.stages[-1].snapshot.data) for result in results}) == 3
