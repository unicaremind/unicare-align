import pytest

from unicare_align import (
    FieldSpec,
    batch_standardization_to_dict,
    standardize_batch,
    validate_batch_standardization_wire,
)


def test_batch_contract_is_versioned_and_validated():
    payload = batch_standardization_to_dict(
        standardize_batch([{"id": "a"}, {"bad": True}], profile=(FieldSpec("id", required=True),))
    )
    validate_batch_standardization_wire(payload)
    assert payload["contract_version"] == "batch-standardization-0.1.0"
    assert payload["status"] == "partial"


def test_batch_contract_rejects_invalid_digest_or_rejection_shape():
    payload = batch_standardization_to_dict(standardize_batch([{"id": "a"}]))
    payload["output_digest"] = "bad"
    with pytest.raises(ValueError, match="output_digest"):
        validate_batch_standardization_wire(payload)
    payload = batch_standardization_to_dict(standardize_batch([{"id": "a"}]))
    payload["rejected_records"] = [{"index": -1, "record": {}, "errors": []}]
    with pytest.raises(ValueError, match="index"):
        validate_batch_standardization_wire(payload)


import json
from pathlib import Path
from jsonschema import Draft202012Validator
from unicare_align import batch_standardization_from_dict


@pytest.mark.parametrize('records', [[], [{'id': 'a'}], [{'bad': True}], [{'id': 'a'}, {'bad': True}]])
def test_roundtrip_and_real_json_schema(records):
    result = standardize_batch(records, profile=(FieldSpec('id', required=True),))
    payload = json.loads(json.dumps(batch_standardization_to_dict(result)))
    schema = json.loads((Path(__file__).parents[1] / 'schemas/batch-standardization-0.1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(payload)
    assert batch_standardization_from_dict(payload) == result


@pytest.mark.parametrize('mutation', [
    lambda p: p['records'][0].update(id='tampered'),
    lambda p: p.update(output_digest='0' * 64),
    lambda p: p.update(status='blocked'),
    lambda p: p.update(status=[]),
    lambda p: p.update(rules_version=' '),
    lambda p: p.update(extra=True),
    lambda p: p.update(records=[1]),
    lambda p: p['rejected_records'][0].update(index=True),
    lambda p: p['rejected_records'][0].update(index=2),
    lambda p: p['rejected_records'].append(dict(p['rejected_records'][0])),
    lambda p: p['rejected_records'][0].update(errors=[]),
    lambda p: p['rejected_records'][0].update(errors=[' ']),
    lambda p: p['rejected_records'][0].update(extra=True),
    lambda p: p['records'][0].update(value=float('nan')),
    lambda p: p['records'][0].update(value=(1, 2)),
    lambda p: p['records'][0].update({1: 'bad key'}),
])
def test_rejects_tampered_or_inconsistent_batch(mutation):
    payload = batch_standardization_to_dict(standardize_batch(
        [{'id': 'a'}, {'bad': True}], profile=(FieldSpec('id', required=True),)))
    mutation(payload)
    with pytest.raises(ValueError):
        batch_standardization_from_dict(payload)


@pytest.mark.parametrize('mutation', [
    lambda p: p.update(status='blocked'),
    lambda p: p.update(rules_version=' '),
    lambda p: p.update(extra=True),
    lambda p: p.update(records=[1]),
    lambda p: p['rejected_records'][0].update(index=True),
    lambda p: p['rejected_records'][0].update(errors=[]),
])
def test_schema_rejects_invalid_structure(mutation):
    payload = batch_standardization_to_dict(standardize_batch(
        [{'id': 'a'}, {'bad': True}], profile=(FieldSpec('id', required=True),)))
    mutation(payload)
    schema = json.loads((Path(__file__).parents[1] / 'schemas/batch-standardization-0.1.0.json').read_text())
    assert list(Draft202012Validator(schema).iter_errors(payload))
