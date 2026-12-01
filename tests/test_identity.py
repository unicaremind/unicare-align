from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from unicare_align import (
    DataEngine, FieldSpec, Pipeline, PipelineStage, Snapshot, QualityReport,
    build_semantic_handoff, handoff_from_dict, handoff_to_dict,
    processing_result_from_dict, processing_result_to_dict,
)
from unicare_align.models import canonical_digest


def run(*, fields=(), schema=None, config=None, version='v1', engine=None):
    return (engine or DataEngine()).process(
        Snapshot('synthetic://identity', [{'id': 'a', 'score': 1}]),
        Pipeline(version, (PipelineStage('validate', lambda rows: rows, validation_fields=fields),), schema=schema or {}),
        configuration=config,
    )


@pytest.mark.parametrize('spec', [
    FieldSpec('id', type='string'), FieldSpec('id', required=True),
    FieldSpec('id', enum=('a',)), FieldSpec('id', pattern='a'),
    FieldSpec('score', minimum=0), FieldSpec('score', maximum=2),
])
def test_profile_rule_changes_invalidate_replay_even_when_output_is_same(spec):
    before = run()
    after = run(fields=(spec,))
    assert before.stages[-1].snapshot.data == after.stages[-1].snapshot.data
    assert before.schema_digest != after.schema_digest
    assert before.replay_key != after.replay_key


def test_schema_content_changes_identity_but_key_order_does_not():
    first = run(schema={'$id': 'example:v1', 'type': 'array'})
    assert first == run(schema={'type': 'array', '$id': 'example:v1'})
    changed = run(schema={'$id': 'example:v1', 'type': 'object'})
    assert changed.schema_digest != first.schema_digest
    assert changed.replay_key != first.replay_key


def test_configuration_is_not_schema_and_still_invalidates_replay():
    first = run(config={'rule': 1})
    second = run(config={'rule': 2})
    assert first.schema_digest == second.schema_digest
    assert first.replay_key != second.replay_key
    assert first.schema_digest != canonical_digest({'rule': 1})


def test_pipeline_and_engine_versions_invalidate_replay():
    first = run()
    assert first.replay_key != run(version='v2').replay_key
    class NewEngine(DataEngine):
        engine_version = '0.2.1'
    assert first.replay_key != run(engine=NewEngine()).replay_key


def test_ordered_stage_profiles_bind_identity():
    snapshot = Snapshot('synthetic://stages', [{'id': 'a'}])
    one = PipelineStage('one', lambda rows: rows, validation_fields=(FieldSpec('id'),))
    two = PipelineStage('two', lambda rows: rows)
    a = DataEngine().process(snapshot, Pipeline('v1', (one, two)))
    b = DataEngine().process(snapshot, Pipeline('v1', (two, one)))
    assert a.schema_digest != b.schema_digest
    assert a.replay_key != b.replay_key


@pytest.mark.parametrize('outcome', ['completed', 'partial', 'blocked', 'failed'])
def test_every_return_path_carries_new_identity(outcome):
    def transform(rows):
        if outcome == 'failed':
            raise RuntimeError('unavailable')
        return rows
    rows = [{'id': 'a'}] if outcome != 'blocked' else [{}]
    if outcome == 'partial':
        rows.append({})
    result = DataEngine().process(Snapshot('synthetic://paths', rows), Pipeline(
        'v1', (PipelineStage('validate', transform, validation_fields=(FieldSpec('id', required=True),)),)))
    assert result.status == outcome
    assert result.contract_version == 'processing-result-0.3.0'
    schema = json.loads((Path(__file__).parents[1] / 'schemas/processing-result-0.3.0.json').read_text())
    Draft202012Validator(schema).validate(processing_result_to_dict(result))
    assert processing_result_from_dict(processing_result_to_dict(result)) == result


def test_old_receipts_remain_readable_without_relabelling_identity():
    current = run()
    old_config = canonical_digest({})
    old_replay = sha256(f'{current.input_snapshot_digest}:v1:{old_config}'.encode()).hexdigest()
    old = replace(current, contract_version='processing-result-0.2.0', engine_version='0.1.0',
                  schema_digest=old_config, replay_key=old_replay)
    assert processing_result_from_dict(processing_result_to_dict(old)) == old
    assert current.replay_key != old.replay_key
    for result, version in [(old, '0.2.0'), (current, '0.3.0')]:
        handoff = build_semantic_handoff(result, tenant_id='test', handoff_id='h', purpose='test')
        assert handoff.contract_version == f'semantic-handoff-{version}'
        assert handoff_from_dict(handoff_to_dict(handoff)) == handoff
        schema = json.loads((Path(__file__).parents[1] / f'schemas/semantic-handoff-{version}.json').read_text())
        Draft202012Validator(schema).validate(handoff_to_dict(handoff))


def test_new_handoff_cannot_rebind_schema_identity():
    with pytest.raises(ValueError, match='must match'):
        build_semantic_handoff(run(), tenant_id='test', handoff_id='h', purpose='test', schema_digest='0' * 64)
