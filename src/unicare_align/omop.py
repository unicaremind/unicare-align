"""Zero-dependency FHIR R4 -> OMOP CDM v5.4 deterministic table mapper.

Maps FHIR R4 resources (or a FHIR R4 ``Bundle``) into core OMOP CDM v5.4
analytical tables (``person``, ``visit_occurrence``, ``condition_occurrence``,
``measurement``, ``drug_exposure``, ``procedure_occurrence``):

* Deterministic positive 63-bit integer surrogate IDs derived from SHA-256.
* Terminology concept authority stays external: callers pass an optional
  ``concept_map: Mapping[str, int]`` (keyed by ``"system|code"`` or ``"code"``).
  Unmapped codes map cleanly to standard OMOP ``0`` and are counted in
  ``unmapped_source_codes`` for governance auditing.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Any, Mapping, Sequence

from .models import canonical_digest

OMOP_CDM_VERSION = "5.4"
OMOP_RULES_VERSION = "omop-cdm-5.4-0.1.0"

# Standard OMOP structural concept IDs (not clinical vocabulary authority)
_OMOP_GENDER_CONCEPTS = {"male": 8507, "female": 8532}
_OMOP_VISIT_CONCEPTS = {"IMP": 9201, "AMB": 9202, "EMER": 9203, "PRENC": 9202}
_OMOP_EHR_TYPE_CONCEPT = 32817  # EHR provenance type concept


def omop_surrogate_id(domain: str, natural_key: str) -> int:
    """Deterministic positive 63-bit integer surrogate key for OMOP CDM tables."""
    digest = sha256(f"omop54|{domain}|{natural_key}".encode("utf-8")).digest()
    val = int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)
    return val if val > 0 else 1


def _extract_date_parts(raw: Any) -> tuple[str | None, int | None, int | None, int | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, None, None, None
    m = re.match(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", raw.strip())
    if not m:
        return None, None, None, None
    y, mo, d = m.groups()
    iso = f"{y}-{mo or '01'}-{d or '01'}"
    return iso, int(y), (int(mo) if mo else None), (int(d) if d else None)


def _ref_id(ref_obj: Any) -> str | None:
    if isinstance(ref_obj, Mapping):
        ref = ref_obj.get("reference")
        if isinstance(ref, str) and "/" in ref:
            return ref.split("/", 1)[1].strip() or None
    return None


def _first_coding(concept: Any) -> tuple[str, str]:
    """Return ``(system, code)`` from a FHIR CodeableConcept, falling back to text."""
    if not isinstance(concept, Mapping):
        return "", ""
    codings = concept.get("coding")
    if isinstance(codings, list) and codings and isinstance(codings[0], Mapping):
        sys_val = str(codings[0].get("system") or "").strip()
        code_val = str(codings[0].get("code") or "").strip()
        if code_val:
            return sys_val, code_val
    text = str(concept.get("text") or "").strip()
    return "", text


def _resolve_concept(
    system: str,
    code: str,
    concept_map: Mapping[str, int] | None,
    unmapped_counter: dict[str, int],
    domain: str,
) -> int:
    if not code:
        return 0
    if concept_map:
        if system and f"{system}|{code}" in concept_map:
            return int(concept_map[f"{system}|{code}"])
        if code in concept_map:
            return int(concept_map[code])
    unmapped_counter[domain] = unmapped_counter.get(domain, 0) + 1
    return 0


@dataclass(frozen=True)
class OmopDataset:
    """Deterministic OMOP CDM v5.4 table bundle with audit digest."""

    cdm_version: str
    person: tuple[dict[str, Any], ...]
    visit_occurrence: tuple[dict[str, Any], ...]
    condition_occurrence: tuple[dict[str, Any], ...]
    measurement: tuple[dict[str, Any], ...]
    drug_exposure: tuple[dict[str, Any], ...]
    procedure_occurrence: tuple[dict[str, Any], ...]
    unmapped_source_codes: Mapping[str, int]
    omop_digest: str
    rules_version: str = OMOP_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "cdm_version": self.cdm_version,
            "table_counts": {
                "person": len(self.person),
                "visit_occurrence": len(self.visit_occurrence),
                "condition_occurrence": len(self.condition_occurrence),
                "measurement": len(self.measurement),
                "drug_exposure": len(self.drug_exposure),
                "procedure_occurrence": len(self.procedure_occurrence),
            },
            "person": list(self.person),
            "visit_occurrence": list(self.visit_occurrence),
            "condition_occurrence": list(self.condition_occurrence),
            "measurement": list(self.measurement),
            "drug_exposure": list(self.drug_exposure),
            "procedure_occurrence": list(self.procedure_occurrence),
            "unmapped_source_codes": dict(sorted(self.unmapped_source_codes.items())),
            "omop_digest": self.omop_digest,
            "rules_version": self.rules_version,
        }


def fhir_to_omop(
    resources_or_bundle: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    concept_map: Mapping[str, int] | None = None,
) -> OmopDataset:
    """Convert FHIR R4 resources (or a FHIR Bundle) into OMOP CDM v5.4 tables."""
    if isinstance(resources_or_bundle, Mapping):
        if resources_or_bundle.get("resourceType") != "Bundle":
            raise ValueError("mapping input must be a FHIR Bundle")
        resources = [
            e["resource"]
            for e in (resources_or_bundle.get("entry") or [])
            if isinstance(e, Mapping) and isinstance(e.get("resource"), Mapping)
        ]
    else:
        resources = [dict(r) for r in resources_or_bundle]

    person_rows: list[dict[str, Any]] = []
    visit_rows: list[dict[str, Any]] = []
    cond_rows: list[dict[str, Any]] = []
    meas_rows: list[dict[str, Any]] = []
    drug_rows: list[dict[str, Any]] = []
    proc_rows: list[dict[str, Any]] = []
    unmapped: dict[str, int] = {}

    for idx, res in enumerate(resources, start=1):
        rtype = str(res.get("resourceType") or "")
        rid = str(res.get("id") or f"{rtype.lower()}-{idx}")

        if rtype == "Patient":
            gender_raw = str(res.get("gender") or "unknown").strip().lower()
            _, y, mo, d = _extract_date_parts(res.get("birthDate"))
            person_rows.append({
                "person_id": omop_surrogate_id("person", rid),
                "gender_concept_id": _OMOP_GENDER_CONCEPTS.get(gender_raw, 0),
                "year_of_birth": y,
                "month_of_birth": mo,
                "day_of_birth": d,
                "race_concept_id": 0,
                "ethnicity_concept_id": 0,
                "person_source_value": rid,
                "gender_source_value": gender_raw,
            })

        elif rtype == "Encounter":
            pid = _ref_id(res.get("subject")) or "patient-unknown"
            cls = res.get("class")
            cls_code = str(cls.get("code") or "").strip().upper() if isinstance(cls, Mapping) else ""
            period = res.get("period") if isinstance(res.get("period"), Mapping) else {}
            start_d, _, _, _ = _extract_date_parts(period.get("start"))
            end_d, _, _, _ = _extract_date_parts(period.get("end"))
            visit_rows.append({
                "visit_occurrence_id": omop_surrogate_id("visit", rid),
                "person_id": omop_surrogate_id("person", pid),
                "visit_concept_id": _OMOP_VISIT_CONCEPTS.get(cls_code, 0),
                "visit_start_date": start_d,
                "visit_end_date": end_d or start_d,
                "visit_type_concept_id": _OMOP_EHR_TYPE_CONCEPT,
                "visit_source_value": rid,
            })

        elif rtype == "Condition":
            pid = _ref_id(res.get("subject")) or "patient-unknown"
            eid = _ref_id(res.get("encounter"))
            sys_val, code_val = _first_coding(res.get("code"))
            start_d, _, _, _ = _extract_date_parts(res.get("recordedDate") or res.get("onsetDateTime"))
            cond_rows.append({
                "condition_occurrence_id": omop_surrogate_id("condition", f"{pid}|{rid}"),
                "person_id": omop_surrogate_id("person", pid),
                "condition_concept_id": _resolve_concept(sys_val, code_val, concept_map, unmapped, "condition"),
                "condition_start_date": start_d,
                "condition_type_concept_id": _OMOP_EHR_TYPE_CONCEPT,
                "condition_source_value": code_val,
                "visit_occurrence_id": omop_surrogate_id("visit", eid) if eid else None,
            })

        elif rtype == "Observation":
            pid = _ref_id(res.get("subject")) or "patient-unknown"
            eid = _ref_id(res.get("encounter"))
            sys_val, code_val = _first_coding(res.get("code"))
            meas_d, _, _, _ = _extract_date_parts(res.get("effectiveDateTime"))
            vq = res.get("valueQuantity") if isinstance(res.get("valueQuantity"), Mapping) else None
            val_num = vq.get("value") if vq and isinstance(vq.get("value"), (int, float)) else None
            unit_src = str(vq.get("code") or vq.get("unit") or "") if vq else ""
            val_src = str(val_num) if val_num is not None else str(res.get("valueString") or "")
            meas_rows.append({
                "measurement_id": omop_surrogate_id("measurement", f"{pid}|{rid}"),
                "person_id": omop_surrogate_id("person", pid),
                "measurement_concept_id": _resolve_concept(sys_val, code_val, concept_map, unmapped, "measurement"),
                "measurement_date": meas_d,
                "measurement_type_concept_id": _OMOP_EHR_TYPE_CONCEPT,
                "value_as_number": val_num,
                "value_source_value": val_src,
                "unit_source_value": unit_src,
                "measurement_source_value": code_val,
                "visit_occurrence_id": omop_surrogate_id("visit", eid) if eid else None,
            })

        elif rtype == "MedicationRequest":
            pid = _ref_id(res.get("subject")) or "patient-unknown"
            eid = _ref_id(res.get("encounter"))
            sys_val, code_val = _first_coding(res.get("medicationCodeableConcept"))
            start_d, _, _, _ = _extract_date_parts(res.get("authoredOn"))
            qty = None
            dose_unit = ""
            dosages = res.get("dosageInstruction")
            if isinstance(dosages, list) and dosages and isinstance(dosages[0], Mapping):
                dr = dosages[0].get("doseAndRate")
                if isinstance(dr, list) and dr and isinstance(dr[0], Mapping):
                    dq = dr[0].get("doseQuantity")
                    if isinstance(dq, Mapping):
                        qty = dq.get("value")
                        dose_unit = str(dq.get("code") or dq.get("unit") or "")
            drug_rows.append({
                "drug_exposure_id": omop_surrogate_id("drug", f"{pid}|{rid}"),
                "person_id": omop_surrogate_id("person", pid),
                "drug_concept_id": _resolve_concept(sys_val, code_val, concept_map, unmapped, "drug"),
                "drug_exposure_start_date": start_d,
                "drug_type_concept_id": _OMOP_EHR_TYPE_CONCEPT,
                "quantity": qty,
                "drug_source_value": code_val,
                "dose_unit_source_value": dose_unit,
                "visit_occurrence_id": omop_surrogate_id("visit", eid) if eid else None,
            })

        elif rtype == "Procedure":
            pid = _ref_id(res.get("subject")) or "patient-unknown"
            eid = _ref_id(res.get("encounter"))
            sys_val, code_val = _first_coding(res.get("code"))
            proc_d, _, _, _ = _extract_date_parts(res.get("performedDateTime"))
            proc_rows.append({
                "procedure_occurrence_id": omop_surrogate_id("procedure", f"{pid}|{rid}"),
                "person_id": omop_surrogate_id("person", pid),
                "procedure_concept_id": _resolve_concept(sys_val, code_val, concept_map, unmapped, "procedure"),
                "procedure_date": proc_d,
                "procedure_type_concept_id": _OMOP_EHR_TYPE_CONCEPT,
                "procedure_source_value": code_val,
                "visit_occurrence_id": omop_surrogate_id("visit", eid) if eid else None,
            })

    body = {
        "cdm_version": OMOP_CDM_VERSION,
        "rules_version": OMOP_RULES_VERSION,
        "person": person_rows,
        "visit_occurrence": visit_rows,
        "condition_occurrence": cond_rows,
        "measurement": meas_rows,
        "drug_exposure": drug_rows,
        "procedure_occurrence": proc_rows,
    }
    return OmopDataset(
        cdm_version=OMOP_CDM_VERSION,
        person=tuple(person_rows),
        visit_occurrence=tuple(visit_rows),
        condition_occurrence=tuple(cond_rows),
        measurement=tuple(meas_rows),
        drug_exposure=tuple(drug_rows),
        procedure_occurrence=tuple(proc_rows),
        unmapped_source_codes=unmapped,
        omop_digest=canonical_digest(body),
    )


__all__ = [
    "OMOP_CDM_VERSION",
    "OMOP_RULES_VERSION",
    "OmopDataset",
    "fhir_to_omop",
    "omop_surrogate_id",
]
