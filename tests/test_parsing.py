import pytest

from unicare_align import (
    detect_format, hl7v2_to_fhir, parse_csv_records, parse_hl7v2, parse_payload,
    records_from_json, transform_to_target, validate_fhir_structure, validate_parsed,
)

ADT = "\r".join([
    "MSH|^~\\&|HIS|H1|UNICARE|U1|202611081200||ADT^A01|MSG001|P|2.5",
    "PID|1||P001||Zhang^San||19800102|M",
    "PV1|1|I|W1^101^1||||||||||||||||V0001",
    "OBX|1|NM|8867-4^Heart rate^LN||72|/min",
    "OBX|2|ST|^Note||stable|",
])


def test_detect_format():
    assert detect_format("CSV".lower(), "anything") == "csv"
    assert detect_format("auto", {"a": 1}) == "json"
    assert detect_format("auto", "  MSH|^~\\&|") == "hl7"
    assert detect_format("", "[1]") == "json"
    assert detect_format("auto", "a,b\n1,2") == "csv"
    assert detect_format("auto", "plain") == "json"


def test_parse_hl7v2_accepts_cr_lf_and_crlf():
    for sep in ("\r", "\n", "\r\n"):
        parsed = parse_hl7v2(ADT.replace("\r", sep))
        assert parsed["message_type"] == "ADT^A01"
        assert parsed["segment_count"] == 5
        assert len(parsed["segments"]["OBX"]) == 2


def test_hl7v2_to_fhir_compatibility_output():
    resources = hl7v2_to_fhir(parse_hl7v2(ADT), profile="unicareos-standardization-v1")
    patient, encounter, obs1, obs2 = resources
    assert patient == {
        "resourceType": "Patient", "id": "P001", "identifier": [{"value": "P001"}],
        "name": [{"family": "Zhang", "given": ["San"]}],
        # Compatibility profile: raw HL7 values, not FHIR codes/dates (docs/PARSING.md).
        "gender": "m", "birthDate": "19800102",
    }
    assert encounter["id"] == "V0001" and encounter["class"] == {"code": "I"}
    assert encounter["subject"] == {"reference": "Patient/P001"}
    assert obs1["code"]["coding"][0]["code"] == "8867-4"
    assert (obs1["valueString"], obs1["unit"]) == ("72", "/min")
    # Compatibility quirk: OBX-3 "^Note" yields an empty code, not the obs-N fallback.
    assert obs2["code"]["coding"][0]["code"] == ""
    assert all(validate_fhir_structure(r) == [] for r in resources)


def test_empty_obx3_falls_back_to_positional_code():
    resources = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rOBX|1|ST|||x|"), profile="unicareos-standardization-v1")
    assert resources[0]["code"]["coding"][0]["code"] == "obs-1"
    assert resources[0]["subject"] == {"reference": "Patient/patient-unknown"}


def test_hl7_without_pid_uses_placeholders():
    resources = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rPV1|1|"), profile="unicareos-standardization-v1")
    assert resources == [{"resourceType": "Encounter", "id": "encounter-unknown", "status": "in-progress",
                          "subject": {"reference": "Patient/patient-unknown"}, "class": {"code": "AMB"}}]


def test_parse_payload_by_format():
    parsed, records = parse_payload("csv", "a,b\n1,2\n3,4")
    assert records == [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}] and parsed == {"records": records}
    parsed, records = parse_payload("json", '{"records": [{"x": 1}, 2]}')
    assert parsed == {"records": [{"x": 1}, 2]} and records == [{"x": 1}]
    parsed, records = parse_payload("json", [{"x": 1}])
    assert parsed == {"records": [{"x": 1}]}
    parsed, records = parse_payload("hl7", ADT)
    assert records == [] and parsed["message_type"] == "ADT^A01"
    with pytest.raises(ValueError, match="Unsupported source format: xml"):
        parse_payload("xml", "<a/>")


def test_csv_extra_cells_go_under_none_key():
    assert parse_csv_records("a\n1,2") == [{"a": "1", None: ["2"]}]


def test_records_from_json_shapes():
    assert records_from_json({"a": 1}) == [{"a": 1}]
    assert records_from_json([{"a": 1}, "x"]) == [{"a": 1}]
    assert records_from_json("x") == []


def test_validate_parsed():
    assert validate_parsed("hl7", parse_hl7v2("MSH|^~\\&")) == ["HL7 segment PID is required"]
    assert validate_parsed("hl7", "x") == ["parsed_data must be object for hl7"]
    assert validate_parsed("json", {"records": []}) == ["at least one record is required"]
    assert validate_parsed("csv", {"records": [{"a": "1"}]}) == []


def test_transform_to_target():
    records = {"records": [{"lab_loinc": "2345-7", "value": 5.4}, {"lab_code": "GLU"}]}
    obs = transform_to_target("json", "fhir", records, profile="unicareos-standardization-v1")
    assert [o["code"]["coding"][0]["code"] for o in obs] == ["2345-7", "GLU"]
    assert [o["valueString"] for o in obs] == ["5.4", ""]
    assert transform_to_target("json", "json", records) is records
    assert transform_to_target("json", "csv", records) == records["records"]
    assert transform_to_target("hl7", "fhir", None) == []
    with pytest.raises(ValueError, match="Unsupported target format: xml"):
        transform_to_target("json", "xml", records)


def test_validate_fhir_structure_minimums():
    assert validate_fhir_structure({}) == ["resourceType is required", "id is required"]
    assert validate_fhir_structure({"resourceType": "Encounter", "id": "e"}) == [
        "Encounter.subject.reference is required"]
    assert validate_fhir_structure({"resourceType": "Observation", "id": "o"}) == ["Observation.code is required"]


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="unsupported parsing profile"):
        hl7v2_to_fhir({}, profile="fhir-r5-v9")
