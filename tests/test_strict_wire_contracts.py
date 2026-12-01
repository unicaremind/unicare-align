"""Wire shape validation must precede construction, with no silent coercion."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from unicare_align import (
    DataEngine, Pipeline, PipelineStage, Snapshot, build_semantic_handoff,
    canonical_json, handoff_from_dict, handoff_to_dict,
    processing_result_from_dict, processing_result_to_dict,
    validate_handoff_wire, validate_processing_result_wire,
)


def contracts(version='0.3.0'):
    result = DataEngine().process(Snapshot('input://1', [{'value': 1}]),
        Pipeline('p1', (PipelineStage('copy', lambda rows: rows),)))
    if version == '0.2.0':
        result = replace(result, contract_version='processing-result-0.2.0')
    handoff = build_semantic_handoff(result, tenant_id='tenant-a', handoff_id='h1', purpose='test')
    return processing_result_to_dict(result), handoff_to_dict(handoff)


def schema(prefix, version):
    path = Path(__file__).parents[1] / f'schemas/{prefix}-{version}.json'
    doc = json.loads(path.read_text())
    Draft202012Validator.check_schema(doc)
    return Draft202012Validator(doc)


def set_path(payload, path, value):
    node = payload
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


PROCESSING_BAD = [
    (('input_ref',), 42), (('input_ref',), ''),
    (('engine_version',), []), (('pipeline_version',), None),
    (('replay_key',), False), (('contract_version',), []),
    (('status',), {}), (('status',), 'unknown'),
    (('output_ref',), 1), (('quality_report_ref',), {}),
    (('lineage_ref',), []), (('error',), 5),
    (('rejected_records',), {}), (('stages',), {}),
    (('stages', 0), None), (('stages', 0, 'stage'), 1),
    (('stages', 0, 'snapshot'), []), (('stages', 0, 'snapshot', 'ref'), 1),
    (('stages', 0, 'quality'), []), (('stages', 0, 'quality', 'status'), []),
    (('stages', 0, 'quality', 'score'), '0.5'),
    (('stages', 0, 'quality', 'score'), True),
    (('stages', 0, 'quality', 'score'), -0.01),
    (('stages', 0, 'quality', 'score'), 1.01),
    (('stages', 0, 'quality', 'issues'), [1]),
    (('stages', 0, 'quality', 'issues'), 'warning'),
    (('stages', 0, 'lineage'), [None]),
    (('stages', 0, 'lineage'), 'input://1'),
]


@pytest.mark.parametrize('version', ['0.2.0', '0.3.0'])
@pytest.mark.parametrize('path,bad', PROCESSING_BAD)
def test_processing_rejects_schema_invalid_types_before_deserialization(version, path, bad):
    payload, _ = contracts(version)
    set_path(payload, path, bad)
    assert list(schema('processing-result', version).iter_errors(payload))
    for reader in (validate_processing_result_wire, processing_result_from_dict):
        with pytest.raises(ValueError):
            reader(payload)


@pytest.mark.parametrize('version', ['0.2.0', '0.3.0'])
@pytest.mark.parametrize('field,bad', [
    ('contract_version', []), ('tenant_id', None), ('handoff_id', False),
    ('source_snapshot_ref', 123), ('source_snapshot_digest', 'wrong'),
    ('output_ref', {}), ('schema_digest', ''), ('quality_report_ref', []),
    ('lineage_ref', 1), ('purpose', ''), ('processing_version', None),
    ('metadata', []), ('metadata', {'reference': 1}), ('metadata', {'reference': None}),
])
def test_handoff_rejects_schema_invalid_types_without_string_coercion(version, field, bad):
    _, payload = contracts(version)
    payload[field] = bad
    assert list(schema('semantic-handoff', version).iter_errors(payload))
    for reader in (validate_handoff_wire, handoff_from_dict):
        with pytest.raises(ValueError):
            reader(payload)


@pytest.mark.parametrize('kind', ['processing', 'handoff'])
def test_every_required_field_is_required_and_unknown_fields_are_rejected(kind):
    for version in ('0.2.0', '0.3.0'):
        processing, handoff = contracts(version)
        payload = processing if kind == 'processing' else handoff
        reader = processing_result_from_dict if kind == 'processing' else handoff_from_dict
        for field in payload:
            malformed = dict(payload)
            del malformed[field]
            with pytest.raises(ValueError, match='missing fields'):
                reader(malformed)
        with pytest.raises(ValueError, match='unexpected fields'):
            reader({**payload, 'ignored_authorization': 'allow'})


def test_nested_objects_reject_unknown_or_missing_fields():
    processing, _ = contracts()
    for path in [('stages', 0), ('stages', 0, 'snapshot'), ('stages', 0, 'quality')]:
        node = processing
        for key in path:
            node = node[key]
        for field in node:
            malformed = deepcopy(processing)
            child = malformed
            for key in path:
                child = child[key]
            del child[field]
            with pytest.raises(ValueError, match='missing fields'):
                processing_result_from_dict(malformed)
        malformed = deepcopy(processing)
        set_path(malformed, path, {**node, 'extra': True})
        with pytest.raises(ValueError, match='unexpected fields'):
            processing_result_from_dict(malformed)


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -float('inf'), (1, 2), {1: 'value'}, {1, 2}])
def test_arbitrary_snapshot_and_rejections_still_require_finite_json(bad):
    for path in [('stages', 0, 'snapshot', 'data'), ('rejected_records',)]:
        payload, _ = contracts()
        set_path(payload, path, [bad])
        with pytest.raises(ValueError):
            processing_result_from_dict(payload)
        with pytest.raises(ValueError):
            canonical_json(payload)


def test_cyclic_and_excessively_deep_json_raise_value_error():
    cyclic = []
    cyclic.append(cyclic)
    deep = []
    for _ in range(1500):
        deep = [deep]
    for bad in (cyclic, deep):
        payload, _ = contracts()
        payload['stages'][0]['snapshot']['data'] = bad
        with pytest.raises(ValueError):
            processing_result_from_dict(payload)


@pytest.mark.parametrize('version', ['0.2.0', '0.3.0'])
def test_valid_json_roundtrip_is_lossless(version):
    processing, handoff = contracts(version)
    processing['stages'][0]['quality'].update(score=0, issues=['', 'warning'])
    processing['stages'][0]['snapshot']['data'] = [None, True, {'text': '中文', 'number': 0.25}]
    processing['rejected_records'] = [{'original': {'nested': [False, 1]}}]
    handoff['metadata'] = {'optional': '', 'label': '中文'}
    for prefix, payload, reader, writer in [
        ('processing-result', processing, processing_result_from_dict, processing_result_to_dict),
        ('semantic-handoff', handoff, handoff_from_dict, handoff_to_dict),
    ]:
        schema(prefix, version).validate(payload)
        encoded = json.loads(canonical_json(payload))
        assert writer(reader(encoded)) == encoded


def test_legacy_handoff_schema_reference_is_not_reinterpreted_as_digest():
    _, legacy = contracts('0.2.0')
    legacy['schema_digest'] = 'legacy-schema-ref'
    assert handoff_to_dict(handoff_from_dict(legacy)) == legacy
    legacy['contract_version'] = 'semantic-handoff-0.3.0'
    with pytest.raises(ValueError, match='schema_digest'):
        handoff_from_dict(legacy)


def test_serializers_reject_invalid_model_values():
    processing, handoff = contracts()
    result = processing_result_from_dict(processing)
    with pytest.raises(ValueError, match='input_ref'):
        processing_result_to_dict(replace(result, input_ref=42))
    package = handoff_from_dict(handoff)
    with pytest.raises(ValueError, match='metadata'):
        handoff_to_dict(replace(package, metadata={'reference': 1}))
