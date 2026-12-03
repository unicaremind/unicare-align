"""Unified multimodal clinical de-identification & compliance packaging.

Orchestrates deterministic, referentially consistent de-identification across
four clinical modalities under a single ``(tenant_id, secret)`` scope:
1. Structured EHR / tabular records (``deidentify_batch``: PIPL or HIPAA Safe Harbor).
2. Unstructured Chinese/English clinical notes (``deidentify_text`` with optional
   hybrid ``PhiSpanDetector`` plugins + section-aware ``chunk_clinical_text`` for RAG).
3. DICOM Part 10 metadata headers (``parse_dicom_header`` + ``deidentify_dicom_header``
   with deterministic PS3.15 ``2.25.<int>`` UID remapping).
4. EDF / EDF+ physiological waveforms (``parse_edf_header`` + ``deidentify_edf_bytes``
   preserving waveform sample bytes bit-for-bit).

Optionally runs a post-deid k-anonymity / l-diversity privacy risk gate
(``assess_privacy_risk``) on the structured output and seals all modality
outputs into a single canonical SHA-256 ``package_digest`` with zero raw secrets.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .clinical_chunking import chunk_clinical_text
from .deid import (
    DeidPolicy,
    deidentify_batch,
    hipaa_safe_harbor_policy,
    hmac_pseudonym,
    pipl_clinical_policy,
)
from .dicom_meta import deidentify_dicom_header, parse_dicom_header
from .edf_deid import deidentify_edf_bytes, parse_edf_header
from .models import canonical_digest
from .privacy_risk import PrivacyRiskReport, assess_privacy_risk
from .text_deid import PhiSpanDetector, deidentify_text

MULTIMODAL_RULES_VERSION = "multimodal-0.2.0"


@dataclass(frozen=True)
class MultimodalNoteDeid:
    record_id: str
    patient_pseudonym: str | None
    redacted_text: str
    span_count: int
    spans: tuple[dict[str, Any], ...]
    chunks: tuple[dict[str, Any], ...]
    input_digest: str
    output_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "patient_pseudonym": self.patient_pseudonym,
            "redacted_text": self.redacted_text,
            "span_count": self.span_count,
            "spans": [dict(s) for s in self.spans],
            "chunks": [dict(c) for c in self.chunks],
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
        }


@dataclass(frozen=True)
class MultimodalDicomDeid:
    asset_id: str
    patient_pseudonym: str | None
    profile: str
    tags: dict[str, Any]
    uid_map: dict[str, str]
    input_digest: str
    output_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "patient_pseudonym": self.patient_pseudonym,
            "profile": self.profile,
            "tags": dict(self.tags),
            "uid_map": dict(self.uid_map),
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
        }


@dataclass(frozen=True)
class MultimodalEdfDeid:
    asset_id: str
    patient_pseudonym: str | None
    edf_patient_id: str
    shifted_start_date: str
    date_shift_days: int
    signal_labels: tuple[str, ...]
    redacted_fields: tuple[str, ...]
    samples_bit_identical: bool
    input_digest: str
    output_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "patient_pseudonym": self.patient_pseudonym,
            "edf_patient_id": self.edf_patient_id,
            "shifted_start_date": self.shifted_start_date,
            "date_shift_days": self.date_shift_days,
            "signal_labels": list(self.signal_labels),
            "redacted_fields": list(self.redacted_fields),
            "samples_bit_identical": self.samples_bit_identical,
            "input_digest": self.input_digest,
            "output_digest": self.output_digest,
        }


@dataclass(frozen=True)
class MultimodalDeidPackage:
    package_id: str
    rules_version: str
    policy_name: str
    policy_version: str
    structured_records: tuple[dict[str, Any], ...]
    structured_actions_counts: dict[str, int]
    structured_input_digest: str
    structured_output_digest: str
    notes: tuple[MultimodalNoteDeid, ...]
    dicom_assets: tuple[MultimodalDicomDeid, ...]
    privacy_risk: PrivacyRiskReport | None
    modality_digests: dict[str, str]
    package_digest: str
    edf_assets: tuple[MultimodalEdfDeid, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "rules_version": self.rules_version,
            "policy_name": self.policy_name,
            "policy_version": self.policy_version,
            "structured_records": [dict(r) for r in self.structured_records],
            "structured_actions_counts": dict(self.structured_actions_counts),
            "structured_input_digest": self.structured_input_digest,
            "structured_output_digest": self.structured_output_digest,
            "notes": [n.to_dict() for n in self.notes],
            "dicom_assets": [d.to_dict() for d in self.dicom_assets],
            "edf_assets": [e.to_dict() for e in self.edf_assets],
            "privacy_risk": self.privacy_risk.to_dict() if self.privacy_risk is not None else None,
            "modality_digests": dict(self.modality_digests),
            "package_digest": self.package_digest,
        }


def _resolve_policy(policy: DeidPolicy | str) -> DeidPolicy:
    if isinstance(policy, DeidPolicy):
        return policy
    key = str(policy or "").strip().lower()
    if key in {"pipl", "pipl-clinical", "pipl_clinical"}:
        return pipl_clinical_policy()
    if key in {"hipaa", "hipaa-safe-harbor", "hipaa_safe_harbor"}:
        return hipaa_safe_harbor_policy()
    raise ValueError(f"Unsupported multimodal deid policy: {policy!r}")


def _link_patient_pseudonym(
    raw_patient_id: Any, *, secret: bytes | str, tenant_id: str
) -> str | None:
    if raw_patient_id is None or str(raw_patient_id).strip() == "":
        return None
    return hmac_pseudonym(
        str(raw_patient_id).strip(),
        secret=secret,
        tenant_id=tenant_id,
        namespace="patient",
    )


def run_multimodal_deid_pipeline(
    *,
    secret: bytes | str,
    tenant_id: str,
    structured_records: Sequence[Mapping[str, Any]] = (),
    clinical_notes: Sequence[Mapping[str, Any]] = (),
    dicom_assets: Sequence[Mapping[str, Any]] = (),
    edf_assets: Sequence[Mapping[str, Any]] = (),
    policy: DeidPolicy | str = "pipl-clinical",
    text_mode: str = "placeholder",
    redact_dates: bool = True,
    custom_terms: Sequence[str] = (),
    extra_detectors: Sequence[PhiSpanDetector] = (),
    min_confidence: float = 0.0,
    chunk_notes: bool = True,
    max_chunk_chars: int = 512,
    overlap_chars: int = 64,
    dicom_profile: str = "dicom-basic-profile",
    edf_max_shift_days: int = 365,
    edf_keep_sex: bool = True,
    quasi_identifiers: Sequence[str] = (),
    sensitive_columns: Sequence[str] = (),
    min_k: int = 5,
    min_l: int = 2,
    package_id: str = "multimodal-deid-v1",
) -> MultimodalDeidPackage:
    """Execute unified deterministic de-identification across structured, text, DICOM, and EDF/EDF+ data."""
    key_bytes = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    if len(key_bytes) < 16:
        raise ValueError("secret must be at least 16 bytes")
    tenant = str(tenant_id or "").strip()
    if not tenant:
        raise ValueError("tenant_id must be non-empty")

    resolved_policy = _resolve_policy(policy)

    # 1. Structured modality
    batch_res = deidentify_batch(
        structured_records,
        resolved_policy,
        secret=secret,
        tenant_id=tenant,
    )

    # 2. Clinical free-text modality (+ optional hybrid NER + section-aware RAG chunking)
    note_results: list[MultimodalNoteDeid] = []
    for idx, note in enumerate(clinical_notes):
        record_id = str(note.get("record_id") or f"note-{idx + 1}")
        text = str(note.get("text") or "")
        pid_pseudo = _link_patient_pseudonym(
            note.get("patient_id"), secret=secret, tenant_id=tenant
        )
        t_res = deidentify_text(
            text,
            mode=text_mode,
            secret=secret if text_mode == "hmac" else None,
            tenant_id=tenant if text_mode == "hmac" else None,
            redact_dates=redact_dates,
            custom_terms=custom_terms,
            extra_detectors=extra_detectors,
            min_confidence=min_confidence,
        )
        chunks_tuple: tuple[dict[str, Any], ...] = ()
        if chunk_notes and t_res.redacted_text.strip():
            c_res = chunk_clinical_text(
                t_res.redacted_text,
                source_record_id=record_id,
                max_chars=max_chunk_chars,
                overlap_chars=overlap_chars,
            )
            chunks_tuple = tuple(c.to_dict() for c in c_res.chunks)
        note_results.append(
            MultimodalNoteDeid(
                record_id=record_id,
                patient_pseudonym=pid_pseudo,
                redacted_text=t_res.redacted_text,
                span_count=len(t_res.spans),
                spans=tuple(s.to_dict() for s in t_res.spans),
                chunks=chunks_tuple,
                input_digest=t_res.input_digest,
                output_digest=t_res.output_digest,
            )
        )

    # 3. DICOM Part 10 metadata modality
    dicom_results: list[MultimodalDicomDeid] = []
    for idx, asset in enumerate(dicom_assets):
        asset_id = str(asset.get("asset_id") or f"dicom-{idx + 1}")
        raw_bytes = asset.get("dicom_bytes")
        if raw_bytes is None:
            b64 = asset.get("dicom_base64")
            if not isinstance(b64, str) or not b64.strip():
                raise ValueError(f"DICOM asset {asset_id!r} requires dicom_bytes or dicom_base64")
            raw_bytes = base64.b64decode(b64)
        header = parse_dicom_header(raw_bytes)
        d_res = deidentify_dicom_header(
            header,
            secret=secret,
            tenant_id=tenant,
            profile=dicom_profile,
        )
        pid_raw = asset.get("patient_id") or header.tags.get("PatientID")
        pid_pseudo = _link_patient_pseudonym(pid_raw, secret=secret, tenant_id=tenant)
        d_dict = d_res.to_dict()
        dicom_results.append(
            MultimodalDicomDeid(
                asset_id=asset_id,
                patient_pseudonym=pid_pseudo,
                profile=d_res.profile,
                tags=dict(d_dict.get("tags") or {}),
                uid_map=dict(d_dict.get("uid_map") or {}),
                input_digest=d_res.input_digest,
                output_digest=d_res.output_digest,
            )
        )

    # 4. EDF/EDF+ physiological waveform modality (header-only de-id; samples stay bit-identical)
    edf_results: list[MultimodalEdfDeid] = []
    for idx, asset in enumerate(edf_assets):
        asset_id = str(asset.get("asset_id") or f"edf-{idx + 1}")
        raw_edf = asset.get("edf_bytes")
        if raw_edf is None:
            b64 = asset.get("edf_base64")
            if not isinstance(b64, str) or not b64.strip():
                raise ValueError(f"EDF asset {asset_id!r} requires edf_bytes or edf_base64")
            raw_edf = base64.b64decode(b64)
        edf_header = parse_edf_header(raw_edf)
        raw_parts = [p for p in edf_header.patient_id_raw.split() if p]
        parsed_pid = raw_parts[0] if raw_parts else None
        pid_raw = asset.get("patient_id") or parsed_pid
        pid_pseudo = _link_patient_pseudonym(pid_raw, secret=secret, tenant_id=tenant)
        e_res = deidentify_edf_bytes(
            raw_edf,
            secret=secret,
            tenant_id=tenant,
            patient_id_override=str(pid_raw) if pid_raw is not None else None,
            max_shift_days=edf_max_shift_days,
            keep_sex=edf_keep_sex,
        )
        samples_identical = (
            raw_edf[edf_header.header_bytes :] == e_res.deidentified_bytes[edf_header.header_bytes :]
        )
        edf_results.append(
            MultimodalEdfDeid(
                asset_id=asset_id,
                patient_pseudonym=pid_pseudo,
                edf_patient_id=e_res.pseudonymized_patient_id,
                shifted_start_date=e_res.shifted_start_date,
                date_shift_days=e_res.date_shift_days,
                signal_labels=e_res.signal_labels,
                redacted_fields=e_res.redacted_fields,
                samples_bit_identical=samples_identical,
                input_digest=e_res.input_digest,
                output_digest=e_res.output_digest,
            )
        )

    # 5. Optional post-deid k-anonymity / l-diversity check on structured output
    privacy_report: PrivacyRiskReport | None = None
    qis = tuple(str(c).strip() for c in quasi_identifiers if str(c).strip())
    if qis and batch_res.records:
        privacy_report = assess_privacy_risk(
            batch_res.records,
            quasi_identifiers=qis,
            sensitive_columns=sensitive_columns,
            min_k=min_k,
            min_l=min_l,
        )

    modality_digests = {
        "structured": batch_res.output_digest,
        "notes": canonical_digest([n.to_dict() for n in note_results]),
        "dicom": canonical_digest([d.to_dict() for d in dicom_results]),
        "edf": canonical_digest([e.to_dict() for e in edf_results]),
    }
    if privacy_report is not None:
        modality_digests["privacy_risk"] = privacy_report.report_digest

    package_digest = canonical_digest(
        {
            "package_id": package_id,
            "rules_version": MULTIMODAL_RULES_VERSION,
            "policy_name": resolved_policy.name,
            "policy_version": resolved_policy.version,
            "modality_digests": modality_digests,
        }
    )

    return MultimodalDeidPackage(
        package_id=package_id,
        rules_version=MULTIMODAL_RULES_VERSION,
        policy_name=resolved_policy.name,
        policy_version=resolved_policy.version,
        structured_records=tuple(batch_res.records),
        structured_actions_counts=dict(batch_res.actions_counts),
        structured_input_digest=batch_res.input_digest,
        structured_output_digest=batch_res.output_digest,
        notes=tuple(note_results),
        dicom_assets=tuple(dicom_results),
        edf_assets=tuple(edf_results),
        privacy_risk=privacy_report,
        modality_digests=modality_digests,
        package_digest=package_digest,
    )


__all__ = [
    "MULTIMODAL_RULES_VERSION",
    "MultimodalDeidPackage",
    "MultimodalDicomDeid",
    "MultimodalEdfDeid",
    "MultimodalNoteDeid",
    "run_multimodal_deid_pipeline",
]
