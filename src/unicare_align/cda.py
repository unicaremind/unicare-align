"""Zero-dependency HL7 CDA R2 / China EMR Shared Document XML parser & FHIR mapper.

Parses clinical CDA XML documents using Python's standard library
``xml.etree.ElementTree`` (failing closed on ``<!DOCTYPE`` / ``<!ENTITY`` to
prevent XXE/entity-expansion attacks) and maps structured headers and sections
into deterministic ``CdaDocument`` objects or FHIR R4 ``Patient`` + ``Composition``
resources.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
import xml.etree.ElementTree as ET

from .models import canonical_digest

CDA_RULES_VERSION = "cda-0.1.0"
_CDA_NS = "urn:hl7-org:v3"
_GENDER_MAP = {
    "M": "male", "F": "female", "UN": "unknown",
    "1": "male", "2": "female", "0": "unknown", "9": "unknown",
    "男": "male", "女": "female",
}


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, local_name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _strip_ns(child.tag) == local_name:
            return child
    return None


def _find_children(elem: ET.Element | None, local_name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [child for child in elem if _strip_ns(child.tag) == local_name]


def _iter_descendants(elem: ET.Element | None, local_name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [node for node in elem.iter() if _strip_ns(node.tag) == local_name]


def _flatten_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    raw = " ".join(part.strip() for part in elem.itertext() if part and part.strip())
    return re.sub(r"\s+", " ", raw).strip()


def _format_hl7_date(raw: str) -> str | None:
    cleaned = raw.strip()
    m = re.match(r"^(\d{4})(\d{2})?(\d{2})?", cleaned)
    if not m:
        return None
    y, mo, d = m.groups()
    if mo and d:
        return f"{y}-{mo}-{d}"
    if mo:
        return f"{y}-{mo}"
    return y


@dataclass(frozen=True)
class CdaSection:
    """Single narrative/coded section inside a CDA document."""

    code: str
    code_system: str
    display_name: str
    title: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "code_system": self.code_system,
            "display_name": self.display_name,
            "title": self.title,
            "text": self.text,
        }


@dataclass(frozen=True)
class CdaDocument:
    """Structured representation of a parsed HL7 CDA R2 / China EMR XML document."""

    document_id: str
    template_ids: tuple[str, ...]
    title: str
    effective_time: str | None
    code: str
    code_system: str
    display_name: str
    patient: dict[str, Any]
    custodian: str
    sections: tuple[CdaSection, ...]
    document_digest: str
    rules_version: str = CDA_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "template_ids": list(self.template_ids),
            "title": self.title,
            "effective_time": self.effective_time,
            "code": self.code,
            "code_system": self.code_system,
            "display_name": self.display_name,
            "patient": dict(self.patient),
            "custodian": self.custodian,
            "sections": [s.to_dict() for s in self.sections],
            "document_digest": self.document_digest,
            "rules_version": self.rules_version,
        }


def parse_cda_xml(raw_xml: str) -> CdaDocument:
    """Parse an HL7 CDA R2 / China EMR XML string deterministically and safely."""
    if not isinstance(raw_xml, str) or not raw_xml.strip():
        raise ValueError("raw_xml must be a non-empty XML string")
    if "<!DOCTYPE" in raw_xml.upper() or "<!ENTITY" in raw_xml.upper():
        raise ValueError("DTD / ENTITY declarations are forbidden for security")

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        raise ValueError(f"invalid CDA XML: {exc}") from exc

    if _strip_ns(root.tag) != "ClinicalDocument":
        raise ValueError(f"expected ClinicalDocument root element, got {_strip_ns(root.tag)!r}")

    id_el = _find_child(root, "id")
    doc_id = ""
    if id_el is not None:
        doc_id = (id_el.attrib.get("extension") or id_el.attrib.get("root") or "").strip()
    if not doc_id:
        doc_id = "cda-unknown"

    template_ids = tuple(
        el.attrib.get("root", "").strip()
        for el in _find_children(root, "templateId")
        if el.attrib.get("root", "").strip()
    )
    title = _flatten_text(_find_child(root, "title"))
    eff_el = _find_child(root, "effectiveTime")
    effective_time = _format_hl7_date(eff_el.attrib.get("value", "")) if eff_el is not None else None

    code_el = _find_child(root, "code")
    doc_code = code_el.attrib.get("code", "").strip() if code_el is not None else ""
    doc_code_sys = code_el.attrib.get("codeSystem", "").strip() if code_el is not None else ""
    doc_display = code_el.attrib.get("displayName", "").strip() if code_el is not None else ""

    # Patient extraction from recordTarget/patientRole
    patient: dict[str, Any] = {}
    record_target = _find_child(root, "recordTarget")
    patient_role = _find_child(record_target, "patientRole")
    if patient_role is not None:
        pid_el = _find_child(patient_role, "id")
        if pid_el is not None:
            pid_val = (pid_el.attrib.get("extension") or pid_el.attrib.get("root") or "").strip()
            if pid_val:
                patient["id"] = pid_val
        p_el = _find_child(patient_role, "patient")
        if p_el is not None:
            name_text = _flatten_text(_find_child(p_el, "name"))
            if name_text:
                patient["name"] = name_text
            gender_el = _find_child(p_el, "administrativeGenderCode")
            if gender_el is not None:
                raw_g = (gender_el.attrib.get("code") or gender_el.attrib.get("displayName") or "").strip()
                if raw_g:
                    patient["gender"] = _GENDER_MAP.get(raw_g.upper(), _GENDER_MAP.get(raw_g, "unknown"))
            birth_el = _find_child(p_el, "birthTime")
            if birth_el is not None:
                bdate = _format_hl7_date(birth_el.attrib.get("value", ""))
                if bdate:
                    patient["birth_date"] = bdate

    custodian_name = ""
    custodian = _find_child(root, "custodian")
    if custodian is not None:
        orgs = _iter_descendants(custodian, "representedCustodianOrganization")
        if orgs:
            custodian_name = _flatten_text(_find_child(orgs[0], "name"))

    sections: list[CdaSection] = []
    component = _find_child(root, "component")
    for sec_el in _iter_descendants(component, "section"):
        s_code_el = _find_child(sec_el, "code")
        s_code = s_code_el.attrib.get("code", "").strip() if s_code_el is not None else ""
        s_sys = s_code_el.attrib.get("codeSystem", "").strip() if s_code_el is not None else ""
        s_disp = s_code_el.attrib.get("displayName", "").strip() if s_code_el is not None else ""
        s_title = _flatten_text(_find_child(sec_el, "title"))
        s_text = _flatten_text(_find_child(sec_el, "text"))
        sections.append(
            CdaSection(
                code=s_code,
                code_system=s_sys,
                display_name=s_disp,
                title=s_title,
                text=s_text,
            )
        )

    body = {
        "document_id": doc_id,
        "template_ids": list(template_ids),
        "title": title,
        "effective_time": effective_time,
        "code": doc_code,
        "patient": patient,
        "custodian": custodian_name,
        "sections": [s.to_dict() for s in sections],
    }
    return CdaDocument(
        document_id=doc_id,
        template_ids=template_ids,
        title=title,
        effective_time=effective_time,
        code=doc_code,
        code_system=doc_code_sys,
        display_name=doc_display,
        patient=patient,
        custodian=custodian_name,
        sections=tuple(sections),
        document_digest=canonical_digest(body),
    )


def cda_to_fhir_composition(doc: CdaDocument) -> list[dict[str, Any]]:
    """Map a parsed ``CdaDocument`` to FHIR R4 ``Patient`` + ``Composition`` resources."""
    resources: list[dict[str, Any]] = []
    pid = doc.patient.get("id") or "patient-unknown"
    patient_res: dict[str, Any] = {
        "resourceType": "Patient",
        "id": pid,
        "identifier": [{"value": pid}],
    }
    if doc.patient.get("name"):
        patient_res["name"] = [{"text": doc.patient["name"]}]
    if doc.patient.get("gender"):
        patient_res["gender"] = doc.patient["gender"]
    if doc.patient.get("birth_date"):
        patient_res["birthDate"] = doc.patient["birth_date"]
    resources.append(patient_res)

    comp_sections: list[dict[str, Any]] = []
    for sec in doc.sections:
        entry: dict[str, Any] = {}
        if sec.title:
            entry["title"] = sec.title
        if sec.code:
            coding: dict[str, Any] = {"code": sec.code}
            if sec.display_name:
                coding["display"] = sec.display_name
            entry["code"] = {"coding": [coding]}
        if sec.text:
            entry["text"] = {"status": "generated", "div": f"<div>{sec.text}</div>"}
        if entry:
            comp_sections.append(entry)

    comp_code: dict[str, Any] = {}
    if doc.code:
        coding = {"code": doc.code}
        if doc.display_name:
            coding["display"] = doc.display_name
        comp_code["coding"] = [coding]
    if doc.title:
        comp_code["text"] = doc.title

    composition: dict[str, Any] = {
        "resourceType": "Composition",
        "id": f"composition-{doc.document_id}",
        "status": "final",
        "type": comp_code or {"text": "Clinical Document"},
        "subject": {"reference": f"Patient/{pid}"},
        "date": doc.effective_time or "1970-01-01",
        "title": doc.title or "Clinical Document",
        "section": comp_sections,
    }
    resources.append(composition)
    return resources


__all__ = [
    "CDA_RULES_VERSION",
    "CdaDocument",
    "CdaSection",
    "cda_to_fhir_composition",
    "parse_cda_xml",
]
