"""Profile fhir-r4-v2 output checked against FHIR R4B by an independent library.

Needs the ``conformance`` extra (fhir.resources); skipped without it. The library
validates datatypes and structure but not required value-set bindings, which are
checked here explicitly.
"""

import random

import pytest

from unicare_align import hl7v2_to_fhir, parse_hl7v2, records_to_fhir_observations

pytest.importorskip("fhir.resources.R4B", reason="conformance needs the [conformance] extra")
from fhir.resources.R4B.allergyintolerance import AllergyIntolerance  # noqa: E402
from fhir.resources.R4B.condition import Condition  # noqa: E402
from fhir.resources.R4B.diagnosticreport import DiagnosticReport  # noqa: E402
from fhir.resources.R4B.encounter import Encounter  # noqa: E402
from fhir.resources.R4B.medicationrequest import MedicationRequest  # noqa: E402
from fhir.resources.R4B.observation import Observation  # noqa: E402
from fhir.resources.R4B.patient import Patient  # noqa: E402
from fhir.resources.R4B.procedure import Procedure  # noqa: E402

from test_parsing_fhir_r4 import ADT, V2  # noqa: E402

MODELS = {
    "Patient": Patient,
    "Encounter": Encounter,
    "Observation": Observation,
    "Condition": Condition,
    "DiagnosticReport": DiagnosticReport,
    "MedicationRequest": MedicationRequest,
    "AllergyIntolerance": AllergyIntolerance,
    "Procedure": Procedure,
}
# fhir.resources checks datatypes and structure but not required value-set bindings.
BINDINGS = {
    ("Patient", "gender"): {"male", "female", "other", "unknown"},
    ("Encounter", "status"): {"planned", "arrived", "triaged", "in-progress", "onleave", "finished",
                              "cancelled", "entered-in-error", "unknown"},
    ("Observation", "status"): {"registered", "preliminary", "final", "amended", "corrected", "cancelled",
                                "entered-in-error", "unknown"},
    ("DiagnosticReport", "status"): {"registered", "partial", "preliminary", "final", "amended",
                                     "corrected", "appended", "cancelled", "entered-in-error", "unknown"},
    ("MedicationRequest", "status"): {"active", "on-hold", "cancelled", "completed",
                                      "entered-in-error", "stopped", "draft", "unknown"},
    ("MedicationRequest", "intent"): {"proposal", "plan", "order", "original-order", "reflex-order",
                                      "filler-order", "instance-order", "option"},
}


def conformance_errors(resource):
    errors = []
    try:
        MODELS[resource["resourceType"]].model_validate(resource)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{resource['resourceType']}: {type(exc).__name__}")
    for (kind, element), allowed in BINDINGS.items():
        if resource["resourceType"] == kind and element in resource and resource[element] not in allowed:
            errors.append(f"{kind}.{element}={resource[element]!r}")
    return errors


def _random_hl7(rng):
    alphabet = "AZaz09^~\\&.- _患者"
    segments = ["MSH|^~\\&|S|F|R|F|20261108||" + rng.choice(["ADT^A01", "ADT^A03", "ORU^R01", ""]) + "|C|P|2.5"]
    for name in rng.choices(["PID", "PV1", "OBX", "NTE"], k=rng.randint(1, 6)):
        fields = ["".join(rng.choices(alphabet, k=rng.randint(0, 8))) for _ in range(rng.randint(0, 46))]
        if name == "OBX" and len(fields) > 4:
            fields[1] = rng.choice(["NM", "SN", "ST", "CE", "CWE", "DT", "TS", "TX", ""])
            fields[4] = rng.choice(["72", "-1.5", "<^5", ">=^2.0", "abc", "", "20261108", "A^B^LN", "1^2"])
            if len(fields) > 13:
                fields[13] = rng.choice(["20261108093000+0800", "202611", "2026110899", "", "x"])
        if name == "PID" and len(fields) > 7:
            fields[6] = rng.choice(["19800102", "198013", "1980", "", "19800231"])
            fields[7] = rng.choice(["M", "F", "1", "2", "X", "", "男"])
        segments.append("|".join([name] + fields))
    return rng.choice(["\r", "\n"]).join(segments)


def test_v2_output_conforms_on_a_seeded_random_corpus():
    rng = random.Random(20261108)
    messages = [ADT] + [_random_hl7(rng) for _ in range(1500)]
    resources = []
    for message in messages:
        for tz in (None, "+08:00"):
            resources.extend(hl7v2_to_fhir(parse_hl7v2(message), profile=V2, default_timezone=tz))
    resources.extend(records_to_fhir_observations(
        [{"lab_loinc": "1", "value": v, "unit": u, "status": s}
         for v in (1, 2.5, "3", "x", "", None, True) for u in ("", "mg") for s in ("final", "bogus", "")],
        profile=V2))
    failures = [(r["id"], e) for r in resources for e in conformance_errors(r)]
    assert len(resources) > 3000
    assert failures == []


def test_conformance_check_rejects_the_compatibility_profile():
    """Guards the guard: the legacy output is known non-conformant and must fail here."""
    errors = [e for r in hl7v2_to_fhir(parse_hl7v2(ADT), profile="unicareos-standardization-v1") for e in conformance_errors(r)]
    assert any(e.startswith("Patient") for e in errors)       # birthDate 19800102
    assert any(e.startswith("Observation") for e in errors)   # non-FHIR "unit" key
    assert "Patient.gender='m'" in errors
