"""Input parsing for standardization: format detection, CSV/JSON/HL7 v2, HL7 -> FHIR.

Profile ``unicareos-standardization-v1`` reproduces the UniCareOS standardization
workflow's parsing and transform helpers output for output, so a host can
shadow-compare and cut over without a behaviour change. Its known gaps against the
HL7 v2 and FHIR R4 specifications (raw HL7 gender and birth date, no escape or
repetition handling, a non-FHIR ``unit`` key) are reproduced on purpose.

Profile ``fhir-r4-v2`` is the corrected mapping, selected explicitly: HL7 escape
sequences, repetitions and components are honoured and the output uses FHIR R4
datatypes and required value sets. Both are described in docs/PARSING.md.

Host responsibilities stay out: job envelopes, terminology mapping (the
terminology service is the authority), FHIR profile validation (external),
persistence and event publication. ``validate_fhir_structure`` is a minimum
structural check, not FHIR validation.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import math
import re
from typing import Any

PARSING_PROFILES = ("unicareos-standardization-v1", "fhir-r4-v2")
PARSING_RULES_VERSION = {
    "unicareos-standardization-v1": "standardization-legacy-0.1.0",
    "fhir-r4-v2": "standardization-fhir-r4-0.2.0",
}
SOURCE_FORMATS = ("json", "csv", "hl7")
TARGET_FORMATS = ("fhir", "json", "csv")


def _validate_profile(profile: str) -> None:
    if profile not in PARSING_PROFILES:
        raise ValueError("unsupported parsing profile")


def detect_format(source_format: str, input_data: Any) -> str:
    """Return ``source_format`` unless it is empty or ``auto``; otherwise sniff."""
    if source_format and source_format != "auto":
        return source_format
    if isinstance(input_data, (dict, list)):
        return "json"
    if isinstance(input_data, str):
        stripped = input_data.strip()
        if stripped.startswith("MSH|"):
            return "hl7"
        if stripped.startswith("{") or stripped.startswith("["):
            return "json"
        if "," in stripped and "\n" in stripped:
            return "csv"
    return "json"


def records_from_json(data: Any) -> list[dict[str, Any]]:
    """Records from a list, a ``{"records": [...]}`` object, or a single object."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        if "records" in data and isinstance(data["records"], list):
            return [item for item in data["records"] if isinstance(item, dict)]
        return [data]
    return []


def parse_csv_records(raw_text: str) -> list[dict[str, Any]]:
    """Header-row CSV. Values stay strings; extra cells land under the ``None`` key."""
    return [dict(row) for row in csv.DictReader(io.StringIO(raw_text))]


def parse_hl7v2(raw_message: str) -> dict[str, Any]:
    """Split an HL7 v2 message into segments of ``|``-separated fields.

    Segment terminators CR, LF and CRLF are all accepted. Fields are not split
    further; MSH-9 (``fields[8]`` of MSH) is reported as ``message_type``.
    """
    lines = [line for line in re.split(r"\r?\n|\r", raw_message.strip()) if line]
    segments: dict[str, list[list[str]]] = {}
    for line in lines:
        fields = line.split("|")
        name = fields[0].strip()
        if not name:
            continue
        segments.setdefault(name, []).append(fields)
    message_type = ""
    msh = segments.get("MSH", [])
    if msh and len(msh[0]) > 8:
        message_type = msh[0][8]
    return {
        "message_type": message_type,
        "segments": segments,
        "segment_count": sum(len(v) for v in segments.values()),
    }


def parse_hl7v2_ordered(raw_message: str) -> dict[str, Any]:
    """Like ``parse_hl7v2``, plus ``ordered_segments`` preserving segment order.

    Preserving order enables ``fhir-r4-v2`` to bind each ``OBX`` to its preceding
    ``OBR`` (for multi-panel reports) and each ``NTE`` to its immediately
    preceding ``OBX``, without altering ``parse_hl7v2`` legacy pin digests.
    """
    lines = [line for line in re.split(r"\r?\n|\r", raw_message.strip()) if line]
    segments: dict[str, list[list[str]]] = {}
    ordered: list[tuple[str, list[str]]] = []
    for line in lines:
        fields = line.split("|")
        name = fields[0].strip()
        if not name:
            continue
        segments.setdefault(name, []).append(fields)
        ordered.append((name, fields))
    message_type = ""
    msh = segments.get("MSH", [])
    if msh and len(msh[0]) > 8:
        message_type = msh[0][8]
    return {
        "message_type": message_type,
        "segments": segments,
        "segment_count": len(ordered),
        "ordered_segments": ordered,
    }


def parse_payload(detected_format: str, input_data: Any) -> tuple[Any, list[dict[str, Any]]]:
    """Parse ``input_data`` in ``detected_format``; return (parsed_data, records).

    HL7 yields the segment map and no records; CSV yields ``{"records": ...}``;
    JSON strings are decoded, and an object is returned as parsed data unchanged.
    """
    if detected_format == "hl7":
        return parse_hl7v2(str(input_data or "")), []
    if detected_format == "csv":
        records = parse_csv_records(str(input_data or ""))
        return {"records": records}, records
    if detected_format == "json":
        loaded = json.loads(input_data) if isinstance(input_data, str) else input_data
        records = records_from_json(loaded)
        return (loaded if isinstance(loaded, dict) else {"records": records}), records
    raise ValueError(f"Unsupported source format: {detected_format}")


def validate_parsed(detected_format: str, parsed_data: Any) -> list[str]:
    """Minimum content checks before mapping: MSH and PID for HL7, one record otherwise."""
    errors: list[str] = []
    if detected_format == "hl7":
        if not isinstance(parsed_data, dict):
            errors.append("parsed_data must be object for hl7")
        else:
            segments = parsed_data.get("segments", {})
            if "MSH" not in segments:
                errors.append("HL7 segment MSH is required")
            if "PID" not in segments:
                errors.append("HL7 segment PID is required")
    elif not records_from_json(parsed_data):
        errors.append("at least one record is required")
    return errors


def _field(fields: list[str], index: int) -> str:
    return str(fields[index]).strip() if index < len(fields) else ""


def hl7v2_to_fhir(
    parsed_hl7: Any, *, profile: str = "fhir-r4-v2",
    default_timezone: str | None = None,
) -> list[dict[str, Any]]:
    """Map PID, the first PV1 and every OBX to Patient, Encounter and Observations.

    ``default_timezone`` (``fhir-r4-v2`` only, e.g. ``"+08:00"``) applies to HL7
    date-times that carry a time but no offset; without it such values are
    reduced to their date, because FHIR forbids a time without a timezone.
    """
    _validate_profile(profile)
    if profile == "fhir-r4-v2":
        return _hl7v2_to_fhir_r4(parsed_hl7, default_timezone)
    if default_timezone is not None:
        raise ValueError("default_timezone applies to the fhir-r4-v2 profile only")
    segments = parsed_hl7.get("segments", {}) if isinstance(parsed_hl7, dict) else {}
    resources: list[dict[str, Any]] = []

    pid_list = segments.get("PID", [])
    if pid_list:
        pid = pid_list[0]
        patient_id = _field(pid, 3) or "patient-unknown"
        family_given = _field(pid, 5)
        family = given = ""
        if "^" in family_given:
            parts = family_given.split("^")
            family = parts[0].strip()
            given = parts[1].strip() if len(parts) > 1 else ""
        else:
            family = family_given
        resources.append({
            "resourceType": "Patient",
            "id": patient_id,
            "identifier": [{"value": patient_id}],
            "name": [{"family": family, "given": [given] if given else []}],
            "gender": _field(pid, 8).lower() or "unknown",
            "birthDate": _field(pid, 7),
        })

    pv1_list = segments.get("PV1", [])
    if pv1_list:
        pv1 = pv1_list[0]
        patient_ref = resources[0]["id"] if resources else "patient-unknown"
        resources.append({
            "resourceType": "Encounter",
            "id": _field(pv1, 19) or "encounter-unknown",
            "status": "in-progress",
            "subject": {"reference": f"Patient/{patient_ref}"},
            "class": {"code": _field(pv1, 2) or "AMB"},
        })

    for index, obx in enumerate(segments.get("OBX", []), start=1):
        code_raw = _field(obx, 3)
        patient_ref = resources[0]["id"] if resources else "patient-unknown"
        resources.append({
            "resourceType": "Observation",
            "id": f"observation-{index}",
            "status": "final",
            "subject": {"reference": f"Patient/{patient_ref}"},
            "code": {"coding": [{
                "system": "http://loinc.org",
                "code": code_raw.split("^")[0] if code_raw else f"obs-{index}",
            }]},
            "valueString": _field(obx, 5),
            "unit": _field(obx, 6),
        })
    return resources


def records_to_fhir_observations(
    records: list[dict[str, Any]], *, profile: str = "fhir-r4-v2",
) -> list[dict[str, Any]]:
    """One Observation per record from ``lab_loinc``/``lab_code`` and ``value``/``result``."""
    _validate_profile(profile)
    if profile == "fhir-r4-v2":
        return [_record_observation_r4(record, index) for index, record in enumerate(records, start=1)]
    return [
        {
            "resourceType": "Observation",
            "id": f"observation-{index + 1}",
            "status": "final",
            "code": {"coding": [{
                "system": "http://loinc.org",
                "code": str(record.get("lab_loinc") or record.get("lab_code") or "unknown"),
            }]},
            "valueString": str(record.get("value") or record.get("result") or ""),
        }
        for index, record in enumerate(records)
    ]


def transform_to_target(
    source_format: str, target_format: str, parsed_data: Any,
    *, profile: str = "fhir-r4-v2", default_timezone: str | None = None,
) -> Any:
    """Produce the target payload: FHIR resources, the parsed JSON, or a record list."""
    _validate_profile(profile)
    if source_format == "hl7" and target_format == "fhir":
        return hl7v2_to_fhir(parsed_data, profile=profile, default_timezone=default_timezone)
    if target_format == "json":
        return parsed_data
    if target_format == "csv":
        return records_from_json(parsed_data)
    if target_format == "fhir":
        return records_to_fhir_observations(records_from_json(parsed_data), profile=profile)
    raise ValueError(f"Unsupported target format: {target_format}")


def validate_fhir_structure(resource: dict[str, Any]) -> list[str]:
    """Minimum structure: resourceType and id; Patient.identifier,
    Encounter.subject.reference, Observation.code. Not FHIR validation."""
    errors: list[str] = []
    resource_type = resource.get("resourceType")
    if not resource_type:
        errors.append("resourceType is required")
    if not resource.get("id"):
        errors.append("id is required")
    if resource_type == "Patient" and not resource.get("identifier"):
        errors.append("Patient.identifier is required")
    if resource_type == "Encounter":
        subject = resource.get("subject")
        if not isinstance(subject, dict) or not subject.get("reference"):
            errors.append("Encounter.subject.reference is required")
    if resource_type == "Observation" and not resource.get("code"):
        errors.append("Observation.code is required")
    return errors


# ---------------------------------------------------------------------------
# Profile fhir-r4-v2: corrected HL7 v2 -> FHIR R4 mapping
# ---------------------------------------------------------------------------

_FHIR_ID = re.compile(r"[A-Za-z0-9\-.]{1,64}")
_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
_DTM = re.compile(r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:\.\d{1,4})?([+-]\d{4})?$")
_TZ = re.compile(r"^[+-]\d{2}:\d{2}$|^Z$")

# HL7 Table 0001, plus GB/T 2261.1 numeric codes and Chinese text seen in HIS feeds.
_GENDER = {"M": "male", "F": "female", "O": "other", "A": "other", "N": "other", "U": "unknown",
           "1": "male", "2": "female", "0": "unknown", "9": "unknown",
           "男": "male", "女": "female", "未知": "unknown"}
# OBX-11 result status -> Observation.status.
_OBX_STATUS = {"F": "final", "C": "corrected", "P": "preliminary", "R": "preliminary",
               "X": "cancelled", "D": "entered-in-error", "W": "entered-in-error"}
# PV1-2 patient class -> v3-ActCode.
_PATIENT_CLASS = {"I": "IMP", "O": "AMB", "E": "EMER", "P": "PRENC"}
# ADT trigger event -> Encounter.status.
_ADT_STATUS = {"A01": "in-progress", "A02": "in-progress", "A04": "in-progress", "A06": "in-progress",
               "A07": "in-progress", "A13": "in-progress", "A03": "finished", "A05": "planned",
               "A11": "cancelled"}
_CODE_SYSTEMS = {"LN": "http://loinc.org", "LOINC": "http://loinc.org",
                 "SCT": "http://snomed.info/sct", "SNM": "http://snomed.info/sct",
                 "UCUM": "http://unitsofmeasure.org", "I10": "http://hl7.org/fhir/sid/icd-10",
                 "ICD10": "http://hl7.org/fhir/sid/icd-10"}
_ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
_NULL_FLAVOR = "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"
_ID_TYPE = "http://terminology.hl7.org/CodeSystem/v2-0203"
_INTERPRETATION_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
# HL7 Table 0078 -> v3-ObservationInterpretation codes
_INTERPRETATION_CODES = {
    "L": "Low", "H": "High", "LL": "Critical low", "HH": "Critical high",
    "A": "Abnormal", "AA": "Critical abnormal", "N": "Normal",
    "POS": "Positive", "NEG": "Negative", "U": "Significant change up",
    "D": "Significant change down", "B": "Better", "W": "Worse",
    "S": "Susceptible", "R": "Resistant", "I": "Intermediate",
}
# OBR-25 result status -> DiagnosticReport.status (HL7 Table 0123)
_OBR_STATUS = {
    "F": "final", "P": "preliminary", "C": "corrected", "A": "partial",
    "R": "preliminary", "X": "cancelled", "I": "registered", "O": "registered",
}
# ORC-5 order status -> MedicationRequest.status (HL7 Table 0038)
_ORC_STATUS = {
    "A": "active", "IP": "active", "SC": "active", "CM": "completed",
    "CA": "cancelled", "DC": "cancelled", "HD": "on-hold", "ER": "entered-in-error",
}
# AL1-4 allergy severity -> AllergyIntolerance.criticality
_AL1_CRITICALITY = {"SV": "high", "MI": "low", "MO": "low", "U": "unable-to-assess"}
_ALLERGY_CLINICAL_STATUS = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"


class _Encoding:
    """Separators from MSH-2 (default ``^~\\&``); the field separator must be ``|``."""

    def __init__(self, segments: dict[str, list[list[str]]]) -> None:
        msh = segments.get("MSH", [])
        chars = msh[0][1] if msh and len(msh[0]) > 1 else ""
        chars = chars if len(chars) >= 4 else "^~\\&"
        self.component, self.repetition, self.escape, self.subcomponent = chars[:4]

    def unescape(self, text: str) -> str:
        if self.escape not in text:
            return text
        e = self.escape
        replacements = {"F": "|", "S": self.component, "T": self.subcomponent,
                        "R": self.repetition, "E": self.escape, ".br": "\n"}
        out, i = [], 0
        while i < len(text):
            if text[i] == e:
                end = text.find(e, i + 1)
                if end != -1 and text[i + 1:end] in replacements:
                    out.append(replacements[text[i + 1:end]])
                    i = end + 1
                    continue
            out.append(text[i])
            i += 1
        return "".join(out)

    def repetitions(self, field: str) -> list[str]:
        return [r for r in field.split(self.repetition)] if field else []

    def components(self, value: str) -> list[str]:
        return [self.unescape(c.split(self.subcomponent)[0]).strip() for c in value.split(self.component)]


def _field_raw(fields: list[str], index: int) -> str:
    return fields[index] if index < len(fields) else ""


def _first_components(enc: _Encoding, fields: list[str], index: int) -> list[str]:
    reps = enc.repetitions(_field_raw(fields, index))
    return enc.components(reps[0]) if reps else [""]


def _comp(components: list[str], index: int) -> str:
    return components[index] if index < len(components) else ""


def _code(value: str) -> str:
    """A FHIR ``code``: no leading, trailing or repeated whitespace ("" when nothing is left)."""
    return " ".join(value.split())


def _fhir_id(value: str, prefix: str) -> str:
    """A valid FHIR id: the value itself when allowed, else a stable hash of it."""
    if _FHIR_ID.fullmatch(value):
        return value
    return f"{prefix}-{sha256(value.encode()).hexdigest()[:16]}"


def _parse_dtm(value: str):
    """Split an HL7 DTM into (date text, datetime or None, offset or None); None if invalid."""
    match = _DTM.match(value.strip())
    if not match:
        return None
    year, month, day, hour, minute, second, offset = match.groups()
    try:
        datetime(int(year), int(month or 1), int(day or 1), int(hour or 0), int(minute or 0), int(second or 0))
    except ValueError:
        return None
    date_text = year + (f"-{month}" if month else "") + (f"-{day}" if month and day else "")
    if not (month and day and hour):
        return date_text, None, None
    moment = datetime(int(year), int(month), int(day), int(hour), int(minute or 0), int(second or 0))
    return date_text, moment, offset


def _offset(text: str) -> timezone:
    sign = -1 if text[0] == "-" else 1
    hours, minutes = (int(text[1:3]), int(text[-2:])) if text != "Z" else (0, 0)
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _fhir_datetime(value: str, default_timezone: str | None) -> str | None:
    """FHIR dateTime: keep the time only with an offset (from the value or the default)."""
    parsed = _parse_dtm(value) if value else None
    if parsed is None:
        return None
    date_text, moment, offset = parsed
    if moment is None:
        return date_text
    tz_text = (offset[:3] + ":" + offset[3:]) if offset else default_timezone
    if tz_text is None:
        return date_text
    try:
        return moment.replace(tzinfo=_offset(tz_text)).isoformat()
    except ValueError:  # an out-of-range offset such as +2500: keep only the date
        return date_text


def _number(text: str) -> int | float | None:
    if not _NUMBER.match(text):
        return None
    return float(text) if any(c in text for c in ".") else int(text)


def _coding(components: list[str]) -> dict[str, Any]:
    """CodeableConcept from a CE/CWE: identifier, text, coding system name."""
    code, text, system = _code(_comp(components, 0)), _comp(components, 1), _comp(components, 2)
    concept: dict[str, Any] = {}
    if code:
        coding: dict[str, Any] = {"code": code}
        if system.upper() in _CODE_SYSTEMS:
            coding["system"] = _CODE_SYSTEMS[system.upper()]
        if text:
            coding["display"] = text
        concept["coding"] = [coding]
    if text:
        concept["text"] = text
    return concept or {"text": "unknown"}


def _quantity(value: int | float, unit_components: list[str], comparator: str | None = None) -> dict[str, Any]:
    quantity: dict[str, Any] = {"value": value}
    if comparator:
        quantity["comparator"] = comparator
    unit_code, unit_text, unit_system = (_code(_comp(unit_components, 0)), _comp(unit_components, 1),
                                         _comp(unit_components, 2))
    if unit_code or unit_text:
        quantity["unit"] = unit_text or unit_code
    if unit_code and unit_system.upper() == "UCUM":
        quantity["system"] = _CODE_SYSTEMS["UCUM"]
        quantity["code"] = unit_code
    return quantity


def _observation_value(enc: _Encoding, obx: list[str], default_timezone: str | None) -> dict[str, Any]:
    value_type = _field_raw(obx, 2).strip().upper()
    reps = enc.repetitions(_field_raw(obx, 5))
    if not reps or not reps[0].strip():
        return {}
    raw = reps[0]
    units = _first_components(enc, obx, 6)
    if value_type == "NM":
        number = _number(enc.unescape(raw).strip())
        if number is not None:
            return {"valueQuantity": _quantity(number, units)}
    elif value_type == "SN":
        comps = enc.components(raw)
        comparator = _comp(comps, 0)
        number = _number(_comp(comps, 1))
        if number is not None and not _comp(comps, 2) and not _comp(comps, 3) and comparator in ("", "<", ">", "<=", ">="):
            return {"valueQuantity": _quantity(number, units, comparator or None)}
    elif value_type in ("CE", "CWE", "CNE"):
        return {"valueCodeableConcept": _coding(enc.components(raw))}
    elif value_type in ("DT", "DTM", "TS"):
        moment = _fhir_datetime(enc.unescape(raw), default_timezone)
        if moment is not None:
            return {"valueDateTime": moment}
    return {"valueString": enc.unescape(raw)}


def _hl7v2_to_fhir_r4(parsed_hl7: Any, default_timezone: str | None) -> list[dict[str, Any]]:
    if default_timezone is not None:
        try:
            if not _TZ.match(default_timezone):
                raise ValueError
            _offset(default_timezone)
        except ValueError:
            raise ValueError("default_timezone must look like +08:00 or Z") from None
    segments = parsed_hl7.get("segments", {}) if isinstance(parsed_hl7, dict) else {}
    message_type = parsed_hl7.get("message_type", "") if isinstance(parsed_hl7, dict) else ""
    enc = _Encoding(segments)
    resources: list[dict[str, Any]] = []
    patient_ref = "patient-unknown"

    pid_list = segments.get("PID", [])
    if pid_list:
        pid = pid_list[0]
        identifiers = []
        for rep in enc.repetitions(_field_raw(pid, 3)):
            comps = enc.components(rep)
            if not _comp(comps, 0):
                continue
            identifier: dict[str, Any] = {"value": _comp(comps, 0)}
            if _code(_comp(comps, 4)):
                identifier["type"] = {"coding": [{"system": _ID_TYPE, "code": _code(_comp(comps, 4))}]}
            if _comp(comps, 3):
                identifier["assigner"] = {"display": _comp(comps, 3)}
            identifiers.append(identifier)
        patient: dict[str, Any] = {"resourceType": "Patient",
                                   "id": _fhir_id(identifiers[0]["value"], "patient") if identifiers else "patient-unknown"}
        if identifiers:
            patient["identifier"] = identifiers
        names = []
        for rep in enc.repetitions(_field_raw(pid, 5)):
            comps = enc.components(rep)
            name: dict[str, Any] = {}
            if _comp(comps, 0):
                name["family"] = _comp(comps, 0)
            given = [g for g in (_comp(comps, 1), _comp(comps, 2)) if g]
            if given:
                name["given"] = given
            if _comp(comps, 3):
                name["suffix"] = [_comp(comps, 3)]
            if _comp(comps, 4):
                name["prefix"] = [_comp(comps, 4)]
            if name:
                names.append(name)
        if names:
            patient["name"] = names
        sex = enc.unescape(_field_raw(pid, 8)).strip().upper()
        if sex:
            patient["gender"] = _GENDER.get(sex, "unknown")
        birth = _parse_dtm(enc.unescape(_field_raw(pid, 7)))
        if birth is not None:
            patient["birthDate"] = birth[0]
        resources.append(patient)
        patient_ref = patient["id"]

    pv1_list = segments.get("PV1", [])
    if pv1_list:
        pv1 = pv1_list[0]
        visit = _comp(_first_components(enc, pv1, 19), 0)
        patient_class = enc.unescape(_field_raw(pv1, 2)).strip().upper()
        trigger = message_type.split(enc.component)[1].strip().upper() if enc.component in message_type else ""
        encounter: dict[str, Any] = {
            "resourceType": "Encounter",
            "id": _fhir_id(visit, "encounter") if visit else "encounter-unknown",
            "status": _ADT_STATUS.get(trigger, "unknown"),
            "class": ({"system": _ACT_CODE, "code": _PATIENT_CLASS[patient_class]}
                      if patient_class in _PATIENT_CLASS else {"system": _NULL_FLAVOR, "code": "UNK"}),
            "subject": {"reference": f"Patient/{patient_ref}"},
        }
        if visit:
            encounter["identifier"] = [{"value": visit}]
        start = _fhir_datetime(_comp(_first_components(enc, pv1, 44), 0), default_timezone)
        end = _fhir_datetime(_comp(_first_components(enc, pv1, 45), 0), default_timezone)
        if start or end:
            encounter["period"] = {k: v for k, v in (("start", start), ("end", end)) if v}
        resources.append(encounter)

    encounter_ref = next((r["id"] for r in resources if r.get("resourceType") == "Encounter"), None)
    observations: list[dict[str, Any]] = []
    for index, obx in enumerate(segments.get("OBX", []), start=1):
        observation: dict[str, Any] = {
            "resourceType": "Observation",
            "id": f"observation-{index}",
            "status": _OBX_STATUS.get(enc.unescape(_field_raw(obx, 11)).strip().upper(), "unknown"),
            "code": _coding(_first_components(enc, obx, 3)),
            "subject": {"reference": f"Patient/{patient_ref}"},
        }
        effective = _fhir_datetime(_comp(_first_components(enc, obx, 14), 0), default_timezone)
        if effective:
            observation["effectiveDateTime"] = effective
        observation.update(_observation_value(enc, obx, default_timezone))
        reference_range = enc.unescape(_field_raw(obx, 7)).strip()
        if reference_range:
            observation["referenceRange"] = [{"text": reference_range}]
        # OBX-8 abnormal flags -> Observation.interpretation (v3-ObservationInterpretation)
        interpretations: list[dict[str, Any]] = []
        for rep in enc.repetitions(_field_raw(obx, 8)):
            flag_text = _comp(enc.components(rep), 0)
            if not flag_text:
                continue
            flag_code = _code(flag_text).upper()
            if flag_code in _INTERPRETATION_CODES:
                interpretations.append({
                    "coding": [{
                        "system": _INTERPRETATION_SYSTEM,
                        "code": flag_code,
                        "display": _INTERPRETATION_CODES[flag_code],
                    }]
                })
            else:
                interpretations.append({"text": flag_text})
        if interpretations:
            observation["interpretation"] = interpretations
        observations.append(observation)
        resources.append(observation)

    # Positional OBX/NTE attribution when ordered_segments is available
    ordered_segments = parsed_hl7.get("ordered_segments") if isinstance(parsed_hl7, dict) else None
    obr_obs_refs: dict[int, list[dict[str, str]]] = {}
    if isinstance(ordered_segments, list):
        current_obr_idx: int | None = None
        current_obx_idx: int | None = None
        seen_obrs = 0
        seen_obxs = 0
        for seg_name, seg_fields in ordered_segments:
            if seg_name == "OBR":
                seen_obrs += 1
                current_obr_idx = seen_obrs
                current_obx_idx = None
            elif seg_name == "OBX":
                seen_obxs += 1
                current_obx_idx = seen_obxs - 1
                if current_obr_idx is not None and current_obx_idx < len(observations):
                    obr_obs_refs.setdefault(current_obr_idx, []).append(
                        {"reference": f"Observation/{observations[current_obx_idx]['id']}"}
                    )
            elif seg_name == "NTE" and current_obx_idx is not None and current_obx_idx < len(observations):
                note_text = enc.unescape(_field_raw(seg_fields, 3)).strip()
                if note_text:
                    observations[current_obx_idx].setdefault("note", []).append({"text": note_text})
    elif observations:
        # Fallback when parsed via legacy parse_hl7v2() without ordered_segments
        notes = []
        for nte in segments.get("NTE", []):
            note_text = enc.unescape(_field_raw(nte, 3)).strip()
            if note_text:
                notes.append({"text": note_text})
        if notes:
            observations[-1]["note"] = notes

    # DG1 diagnosis segments -> FHIR Condition resources
    for index, dg1 in enumerate(segments.get("DG1", []), start=1):
        diag_components = _first_components(enc, dg1, 3)
        diag_text = enc.unescape(_field_raw(dg1, 4)).strip()
        code_concept = _coding(diag_components)
        if diag_text and "text" not in code_concept:
            code_concept["text"] = diag_text
        condition: dict[str, Any] = {
            "resourceType": "Condition",
            "id": f"condition-{index}",
            "subject": {"reference": f"Patient/{patient_ref}"},
            "code": code_concept,
        }
        if encounter_ref:
            condition["encounter"] = {"reference": f"Encounter/{encounter_ref}"}
        recorded = _fhir_datetime(_comp(_first_components(enc, dg1, 5), 0), default_timezone)
        if recorded:
            condition["recordedDate"] = recorded
        resources.append(condition)

    # OBR observation request segments -> FHIR DiagnosticReport resources
    obr_list = segments.get("OBR", [])
    for index, obr in enumerate(obr_list, start=1):
        placer = _comp(_first_components(enc, obr, 2), 0)
        filler = _comp(_first_components(enc, obr, 3), 0)
        report_key = filler or placer
        report: dict[str, Any] = {
            "resourceType": "DiagnosticReport",
            "id": _fhir_id(report_key, "diagnostic-report") if report_key else f"diagnostic-report-{index}",
            "status": _OBR_STATUS.get(enc.unescape(_field_raw(obr, 25)).strip().upper(), "unknown"),
            "code": _coding(_first_components(enc, obr, 4)),
            "subject": {"reference": f"Patient/{patient_ref}"},
        }
        identifiers = []
        if placer:
            identifiers.append({"value": placer})
        if filler and filler != placer:
            identifiers.append({"value": filler})
        if identifiers:
            report["identifier"] = identifiers
        if encounter_ref:
            report["encounter"] = {"reference": f"Encounter/{encounter_ref}"}
        effective = _fhir_datetime(_comp(_first_components(enc, obr, 7), 0), default_timezone)
        if effective:
            report["effectiveDateTime"] = effective
        issued = _fhir_datetime(_comp(_first_components(enc, obr, 22), 0), default_timezone)
        if issued and "T" in issued:
            report["issued"] = issued
        if isinstance(ordered_segments, list):
            if index in obr_obs_refs:
                report["result"] = obr_obs_refs[index]
        elif len(obr_list) == 1 and observations:
            report["result"] = [{"reference": f"Observation/{obs['id']}"} for obs in observations]
        resources.append(report)

    # AL1 allergy segments -> FHIR AllergyIntolerance resources
    for index, al1 in enumerate(segments.get("AL1", []), start=1):
        allergy: dict[str, Any] = {
            "resourceType": "AllergyIntolerance",
            "id": f"allergy-{index}",
            "clinicalStatus": {"coding": [{"system": _ALLERGY_CLINICAL_STATUS, "code": "active"}]},
            "code": _coding(_first_components(enc, al1, 3)),
            "patient": {"reference": f"Patient/{patient_ref}"},
        }
        sev = enc.unescape(_field_raw(al1, 4)).strip().upper()
        if sev in _AL1_CRITICALITY:
            allergy["criticality"] = _AL1_CRITICALITY[sev]
        reactions = [enc.unescape(r).strip() for r in enc.repetitions(_field_raw(al1, 5)) if enc.unescape(r).strip()]
        if reactions:
            allergy["reaction"] = [{"manifestation": [{"text": rx}]} for rx in reactions]
        if encounter_ref:
            allergy["encounter"] = {"reference": f"Encounter/{encounter_ref}"}
        resources.append(allergy)

    # PR1 procedure segments -> FHIR Procedure resources
    for index, pr1 in enumerate(segments.get("PR1", []), start=1):
        proc_code = _coding(_first_components(enc, pr1, 3))
        proc_desc = enc.unescape(_field_raw(pr1, 4)).strip()
        if proc_desc and "text" not in proc_code:
            proc_code["text"] = proc_desc
        procedure: dict[str, Any] = {
            "resourceType": "Procedure",
            "id": f"procedure-{index}",
            "status": "completed",
            "code": proc_code,
            "subject": {"reference": f"Patient/{patient_ref}"},
        }
        if encounter_ref:
            procedure["encounter"] = {"reference": f"Encounter/{encounter_ref}"}
        performed = _fhir_datetime(_comp(_first_components(enc, pr1, 5), 0), default_timezone)
        if performed:
            procedure["performedDateTime"] = performed
        resources.append(procedure)

    # RXE (+ paired ORC) pharmacy order segments -> FHIR MedicationRequest resources
    orc_list = segments.get("ORC", [])
    for index, rxe in enumerate(segments.get("RXE", []), start=1):
        orc = orc_list[index - 1] if index - 1 < len(orc_list) else []
        placer = _comp(_first_components(enc, orc, 2), 0) if orc else ""
        filler = _comp(_first_components(enc, orc, 3), 0) if orc else ""
        order_key = filler or placer
        orc_status = enc.unescape(_field_raw(orc, 5)).strip().upper() if orc else ""
        med_req: dict[str, Any] = {
            "resourceType": "MedicationRequest",
            "id": _fhir_id(order_key, "medication-request") if order_key else f"medication-request-{index}",
            "status": _ORC_STATUS.get(orc_status, "unknown"),
            "intent": "order",
            "medicationCodeableConcept": _coding(_first_components(enc, rxe, 2)),
            "subject": {"reference": f"Patient/{patient_ref}"},
        }
        identifiers = []
        if placer:
            identifiers.append({"value": placer})
        if filler and filler != placer:
            identifiers.append({"value": filler})
        if identifiers:
            med_req["identifier"] = identifiers
        if encounter_ref:
            med_req["encounter"] = {"reference": f"Encounter/{encounter_ref}"}
        if orc:
            authored = _fhir_datetime(_comp(_first_components(enc, orc, 9), 0), default_timezone)
            if authored:
                med_req["authoredOn"] = authored
        dose_num = _number(enc.unescape(_field_raw(rxe, 3)).strip())
        dose_units = _first_components(enc, rxe, 5)
        instr_text = enc.unescape(_field_raw(rxe, 7)).strip()
        dosage: dict[str, Any] = {}
        if instr_text:
            dosage["text"] = instr_text
        if dose_num is not None:
            dosage["doseAndRate"] = [{"doseQuantity": _quantity(dose_num, dose_units)}]
        if dosage:
            med_req["dosageInstruction"] = [dosage]
        resources.append(med_req)
    return resources


_OBSERVATION_STATUS = {"registered", "preliminary", "final", "amended", "corrected", "cancelled",
                       "entered-in-error", "unknown"}


def _record_observation_r4(record: dict[str, Any], index: int) -> dict[str, Any]:
    """Observation from a JSON/CSV record: LOINC only for ``lab_loinc``; typed value."""
    loinc = _code(str(record.get("lab_loinc") or ""))
    local = _code(str(record.get("lab_code") or ""))
    if loinc:
        code: dict[str, Any] = {"coding": [{"system": "http://loinc.org", "code": loinc}]}
    elif local:
        code = {"coding": [{"code": local}]}
    else:
        code = {"text": "unknown"}
    status = str(record.get("status") or "").strip().lower()
    observation: dict[str, Any] = {
        "resourceType": "Observation",
        "id": f"observation-{index}",
        "status": status if status in _OBSERVATION_STATUS else "unknown",
        "code": code,
    }
    value = record.get("value")
    if value is None or value == "":
        value = record.get("result")
    if isinstance(value, bool):
        observation["valueBoolean"] = value
    elif isinstance(value, (int, float)):
        if math.isfinite(value):
            observation["valueQuantity"] = _quantity(value, [str(record.get("unit") or "")])
    elif isinstance(value, str) and value.strip():
        number = _number(value.strip())
        if number is not None:
            observation["valueQuantity"] = _quantity(number, [str(record.get("unit") or "")])
        else:
            observation["valueString"] = value
    return observation
