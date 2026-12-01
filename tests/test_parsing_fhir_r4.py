"""Profile fhir-r4-v2: corrected HL7 v2 -> FHIR R4 mapping."""

import random

import pytest

from unicare_align import hl7v2_to_fhir, parse_hl7v2, records_to_fhir_observations, transform_to_target

V2 = "fhir-r4-v2"
ADT = "\r".join([
    "MSH|^~\\&|HIS|H1|UNICARE|U1|20261108120000+0800||ADT^A01|MSG001|P|2.5",
    "PID|1||MRN001^^^HOSP^MR~ID123^^^^NI||Zhang^San^^^Dr.~张三||19800102|M",
    "PV1|1|I|W1^101^1||||||||||||||||V0001|||||||||||||||||||||||||202611080900+0800",
    "OBX|1|NM|8867-4^Heart rate^LN||72|/min^per minute^UCUM|60-100|N|||F|||20261108093000+0800",
    "OBX|2|ST|^Note||stable \\T\\ improving||||||R",
    "OBX|3|CE|1234^Blood type^L||A^Type A^LOCAL||||||C",
    "OBX|4|SN|2345-7^Glucose^LN||<^5.5|mmol/L||||||",
])


def by_type(resources, kind):
    return [r for r in resources if r["resourceType"] == kind]


def test_patient_identifiers_names_gender_and_birth_date():
    patient = by_type(hl7v2_to_fhir(parse_hl7v2(ADT), profile=V2), "Patient")[0]
    assert patient["id"] == "MRN001"
    assert patient["identifier"] == [
        {"value": "MRN001", "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                                 "code": "MR"}]}, "assigner": {"display": "HOSP"}},
        {"value": "ID123", "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                                "code": "NI"}]}},
    ]
    assert patient["name"] == [{"family": "Zhang", "given": ["San"], "prefix": ["Dr."]}, {"family": "张三"}]
    assert patient["gender"] == "male"
    assert patient["birthDate"] == "1980-01-02"


@pytest.mark.parametrize("raw, expected", [
    ("M", "male"), ("f", "female"), ("O", "other"), ("A", "other"), ("U", "unknown"),
    ("1", "male"), ("2", "female"), ("0", "unknown"), ("9", "unknown"), ("女", "female"), ("X", "unknown"),
])
def test_gender_codes(raw, expected):
    patient = hl7v2_to_fhir(parse_hl7v2(f"MSH|^~\\&\rPID|1||P1||||1980|{raw}"), profile=V2)[0]
    assert patient["gender"] == expected


def test_empty_or_invalid_values_are_omitted_not_invented():
    patient = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rPID|1||P1||||19800231|"), profile=V2)[0]
    assert "gender" not in patient and "birthDate" not in patient
    assert hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rPID|1||P1||||198001|"), profile=V2)[0]["birthDate"] == "1980-01"


def test_invalid_fhir_id_is_replaced_by_a_stable_hash():
    patient = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rPID|1||住院号 123"), profile=V2)[0]
    assert patient["id"].startswith("patient-") and len(patient["id"]) == 24
    assert patient["identifier"] == [{"value": "住院号 123"}]
    again = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rPID|1||住院号 123"), profile=V2)[0]
    assert again["id"] == patient["id"]


def test_encounter_class_status_and_period():
    encounter = by_type(hl7v2_to_fhir(parse_hl7v2(ADT), profile=V2), "Encounter")[0]
    assert encounter["id"] == "V0001"
    assert encounter["class"] == {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "IMP"}
    assert encounter["status"] == "in-progress"
    assert encounter["period"] == {"start": "2026-11-08T09:00:00+08:00"}
    discharge = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&|||||||ADT^A03\rPV1|1|X"), profile=V2)[0]
    assert discharge["status"] == "finished"
    assert discharge["class"] == {"system": "http://terminology.hl7.org/CodeSystem/v3-NullFlavor", "code": "UNK"}


def test_observation_values_by_type():
    obs = by_type(hl7v2_to_fhir(parse_hl7v2(ADT), profile=V2), "Observation")
    hr, note, blood, glucose = obs
    assert hr["code"] == {"coding": [{"code": "8867-4", "system": "http://loinc.org", "display": "Heart rate"}],
                          "text": "Heart rate"}
    assert hr["valueQuantity"] == {"value": 72, "unit": "per minute", "system": "http://unitsofmeasure.org",
                                   "code": "/min"}
    assert hr["status"] == "final" and hr["referenceRange"] == [{"text": "60-100"}]
    assert hr["effectiveDateTime"] == "2026-11-08T09:30:00+08:00"
    assert "unit" not in hr
    assert note["valueString"] == "stable & improving" and note["status"] == "preliminary"
    assert note["code"] == {"text": "Note"}
    assert blood["valueCodeableConcept"] == {"coding": [{"code": "A", "display": "Type A"}], "text": "Type A"}
    assert blood["code"]["coding"][0] == {"code": "1234", "display": "Blood type"}  # local: no system
    assert blood["status"] == "corrected"
    assert glucose["valueQuantity"] == {"value": 5.5, "comparator": "<", "unit": "mmol/L"}
    assert glucose["status"] == "unknown"  # empty OBX-11 is not assumed final


def test_non_numeric_nm_falls_back_to_string():
    obs = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rOBX|1|NM|x||>200|"), profile=V2)[0]
    assert obs["valueString"] == ">200"


def test_time_without_offset_needs_default_timezone():
    message = "MSH|^~\\&\rOBX|1|ST|x||v|||||||||202611080930"
    assert hl7v2_to_fhir(parse_hl7v2(message), profile=V2)[0]["effectiveDateTime"] == "2026-11-08"
    with_tz = hl7v2_to_fhir(parse_hl7v2(message), profile=V2, default_timezone="+08:00")[0]
    assert with_tz["effectiveDateTime"] == "2026-11-08T09:30:00+08:00"
    with pytest.raises(ValueError, match="default_timezone"):
        hl7v2_to_fhir(parse_hl7v2(message), profile=V2, default_timezone="+25:00")
    with pytest.raises(ValueError, match="fhir-r4-v2 profile only"):
        hl7v2_to_fhir(parse_hl7v2(message), profile="unicareos-standardization-v1", default_timezone="+08:00")


def test_custom_encoding_characters_and_escapes():
    message = "MSH|$*\\#|A\rPID|1||P9$$$H$MR||Li$Si||2001|F\rOBX|1|ST|c||a\\F\\b\\S\\c\\.br\\d|"
    patient, obs = hl7v2_to_fhir(parse_hl7v2(message), profile=V2)
    assert patient["identifier"][0]["value"] == "P9" and patient["name"] == [{"family": "Li", "given": ["Si"]}]
    assert obs["valueString"] == "a|b$c\nd"


def test_records_path():
    obs = records_to_fhir_observations([
        {"lab_loinc": "2345-7", "value": "5.40", "unit": "mmol/L", "status": "final"},
        {"lab_code": "GLU", "result": 0},
        {"value": "positive"},
        {"value": float("nan")},
    ], profile=V2)
    assert obs[0]["code"]["coding"] == [{"system": "http://loinc.org", "code": "2345-7"}]
    assert obs[0]["valueQuantity"] == {"value": 5.4, "unit": "mmol/L"} and obs[0]["status"] == "final"
    assert obs[1]["code"]["coding"] == [{"code": "GLU"}] and obs[1]["valueQuantity"] == {"value": 0}
    assert obs[1]["status"] == "unknown"
    assert obs[2]["valueString"] == "positive" and obs[2]["code"] == {"text": "unknown"}
    assert "valueQuantity" not in obs[3] and "valueString" not in obs[3]


def test_compatibility_profile_is_unchanged():
    legacy = hl7v2_to_fhir(parse_hl7v2(ADT), profile="unicareos-standardization-v1")
    assert legacy[0]["gender"] == "m" and legacy[0]["birthDate"] == "19800102"
    assert transform_to_target("hl7", "fhir", parse_hl7v2(ADT), profile="unicareos-standardization-v1") == legacy



def test_code_values_have_no_repeated_or_edge_whitespace():
    obs = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rOBX|1|NM| GLU  2 ^Glucose^L||5| mg  dL |"), profile=V2)[0]
    assert obs["code"]["coding"][0]["code"] == "GLU 2"
    assert obs["valueQuantity"] == {"value": 5, "unit": "mg dL"}
    blank = hl7v2_to_fhir(parse_hl7v2("MSH|^~\\&\rOBX|1|ST|   ^Note||x|"), profile=V2)[0]
    assert blank["code"] == {"text": "Note"}
