"""Zero-dependency command-line interface for ``unicare-align``.

Run as ``python -m unicare_align <command>`` or via the ``unicare-align``
console script once configured in ``pyproject.toml``.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, Sequence

from . import __version__
from .cda import cda_to_fhir_composition, parse_cda_xml
from .clinical_chunking import chunk_clinical_text
from .cohort import build_cohort
from .multimodal import run_multimodal_deid_pipeline
from .omop import fhir_to_omop
from .omop_bulk import stream_fhir_ndjson_to_omop_dir
from .privacy_risk import assess_privacy_risk
from .compat import RECOMMENDED_PROFILES, audit_v1_readiness
from .dicom_meta import deidentify_dicom_header, parse_dicom_header
from .fairness import audit_subgroup_fairness
from .contracts import WIRE_VALIDATORS, batch_standardization_to_dict, validate_wire_payload
from .text_deid import deidentify_text
from .drift import BaselineProfile, build_baseline_profile, detect_drift
from .engine import DataEngine
from .fhir_bundle import SUPPORTED_BUNDLE_TYPES, build_fhir_bundle, write_fhir_ndjson
from .parsing import hl7v2_to_fhir, parse_hl7v2, parse_hl7v2_ordered
from .quality import ColumnQualitySpec, DatasetQualitySpec, QualityAccumulator
from .schemas import list_schemas, load_schema
from .linkage import default_patient_linkage_config, link_records
from .standardization import standardize_batch
from .timeline import build_patient_timelines
from .ucum import convert_ucum


def _read_text(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8")


def _read_records(path: str) -> list[dict[str, Any]]:
    raw = _read_text(path).strip()
    if not raw:
        return []
    if raw.startswith("[") or raw.startswith("{"):
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [dict(item) for item in parsed]
        if isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
            return [dict(item) for item in parsed["records"]]
        if isinstance(parsed, dict):
            return [dict(parsed)]
        raise ValueError("JSON input must be an object, a list of objects, or {'records': [...]}")
    rows: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError("JSONL lines must be JSON objects")
        rows.append(item)
    return rows


def _emit_json(payload: Any) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _cmd_version(_args: argparse.Namespace) -> int:
    _emit_json({
        "package": "unicare-align",
        "version": __version__,
        "engine_version": DataEngine.engine_version,
        "contract_version": DataEngine.contract_version,
        "recommended_profiles": dict(RECOMMENDED_PROFILES),
        "schemas": list(list_schemas()),
    })
    return 0


def _cmd_schemas(args: argparse.Namespace) -> int:
    if args.name:
        _emit_json(load_schema(args.name))
    else:
        _emit_json({"schemas": list(list_schemas())})
    return 0


def _cmd_hl7_to_fhir(args: argparse.Namespace) -> int:
    raw = _read_text(args.input)
    parsed = parse_hl7v2_ordered(raw) if args.profile == "fhir-r4-v2" else parse_hl7v2(raw)
    resources = hl7v2_to_fhir(
        parsed,
        profile=args.profile,
        default_timezone=args.default_timezone,
    )
    if args.ndjson:
        sys.stdout.write(write_fhir_ndjson(resources))
    elif args.bundle:
        _emit_json(build_fhir_bundle(resources, bundle_type=args.bundle))
    else:
        _emit_json(resources)
    return 0


def _cmd_standardize(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    result = standardize_batch(rows, format_profile=args.format_profile)
    _emit_json(batch_standardization_to_dict(result))
    return 0


def _parse_quality_spec(spec_path: str) -> DatasetQualitySpec:
    raw = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    cols = tuple(
        ColumnQualitySpec(
            name=c["name"],
            required=bool(c.get("required", False)),
            unique=bool(c.get("unique", False)),
            min_value=c.get("min_value"),
            max_value=c.get("max_value"),
            pattern=c.get("pattern"),
            accuracy_ref_field=c.get("accuracy_ref_field"),
        )
        for c in raw.get("columns", ())
    )
    return DatasetQualitySpec(
        columns=cols,
        freshness_column=raw.get("freshness_column"),
        freshness_threshold_seconds=raw.get("freshness_threshold_seconds"),
        weights=raw.get("weights"),
        entity_type=raw.get("entity_type"),
        consistency_rules=tuple(raw.get("consistency_rules", ())),
    )


def _cmd_profile(args: argparse.Namespace) -> int:
    spec = _parse_quality_spec(args.spec)
    rows = _read_records(args.input)
    now_dt = None
    if args.now:
        text = args.now.strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        now_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    acc = QualityAccumulator(spec)
    acc.update(rows)
    res = acc.finalize(now=now_dt, strict_determinism=args.strict_determinism)
    _emit_json({
        "row_count": res.row_count,
        "overall_score": res.overall_score,
        "dimensions": dict(res.dimensions),
        "breakdown": [
            {
                "dimension": item.dimension,
                "score": item.score,
                "evaluated": item.evaluated,
                "passed": item.passed,
                "details": dict(item.details),
            }
            for item in res.breakdown
        ],
    })
    return 0


def _cmd_drift_baseline(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    baseline = build_baseline_profile(
        rows,
        numeric_columns=tuple(args.numeric or ()),
        categorical_columns=tuple(args.categorical or ()),
        unmapped_columns=tuple(args.unmapped or ()),
        profile_id=args.profile_id,
    )
    _emit_json(baseline.to_dict())
    return 0


def _cmd_drift_check(args: argparse.Namespace) -> int:
    baseline = BaselineProfile.from_dict(json.loads(Path(args.baseline).read_text(encoding="utf-8")))
    rows = _read_records(args.input)
    report = detect_drift(rows, baseline)
    _emit_json(report.to_dict())
    if args.fail_on_alert and report.status == "ALERT":
        return 2
    return 0


def _cmd_ucum(args: argparse.Namespace) -> int:
    res = convert_ucum(
        args.value,
        args.from_unit,
        args.to_unit,
        molar_mass_g_per_mol=args.molar_mass,
        round_digits=args.round,
    )
    _emit_json(res.to_dict())
    return 0


def _cmd_link(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    report = link_records(rows, default_patient_linkage_config())
    _emit_json(report.to_dict())
    return 0


def _cmd_timeline(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    timelines = build_patient_timelines(
        rows,
        episode_gap_hours=args.gap_hours,
    )
    _emit_json({pid: tl.to_dict() for pid, tl in timelines.items()})
    return 0


def _cmd_validate_contract(args: argparse.Namespace) -> int:
    payload = json.loads(_read_text(args.input))
    try:
        validate_wire_payload(args.contract, payload)
    except ValueError as exc:
        _emit_json({"valid": False, "contract": args.contract, "error": str(exc)})
        return 2
    _emit_json({"valid": True, "contract": args.contract})
    return 0


def _cmd_audit_v1(args: argparse.Namespace) -> int:
    profiles = json.loads(_read_text(args.input))
    if not isinstance(profiles, dict):
        raise ValueError("profiles input must be a JSON object mapping domain -> profile")
    report = audit_v1_readiness(profiles)
    _emit_json(report)
    if args.strict and not report["v1_ready"]:
        return 2
    return 0


def _cmd_deid_text(args: argparse.Namespace) -> int:
    raw = _read_text(args.input)
    res = deidentify_text(
        raw,
        mode=args.mode,
        secret=args.secret,
        tenant_id=args.tenant_id,
        redact_dates=not args.keep_dates,
        custom_terms=tuple(args.custom_term or ()),
    )
    _emit_json(res.to_dict())
    return 0


def _cmd_chunk_text(args: argparse.Namespace) -> int:
    raw = _read_text(args.input)
    res = chunk_clinical_text(
        raw,
        source_record_id=args.record_id,
        max_chars=args.max_chars,
        overlap_chars=args.overlap_chars,
    )
    _emit_json(res.to_dict())
    return 0


def _cmd_fairness_audit(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    report = audit_subgroup_fairness(
        rows,
        group_columns=tuple(args.group),
        feature_columns=tuple(args.feature or ()),
        label_column=args.label,
    )
    _emit_json(report.to_dict())
    if args.fail_on_alert and report.status == "ALERT":
        return 2
    return 0


def _cmd_cda_to_fhir(args: argparse.Namespace) -> int:
    doc = parse_cda_xml(_read_text(args.input))
    _emit_json(cda_to_fhir_composition(doc))
    return 0


def _cmd_dicom_inspect(args: argparse.Namespace) -> int:
    raw_bytes = Path(args.input).read_bytes()
    header = parse_dicom_header(raw_bytes)
    if args.deid:
        if not args.secret or not args.tenant_id:
            raise ValueError("--deid requires --secret and --tenant-id")
        res = deidentify_dicom_header(header, secret=args.secret, tenant_id=args.tenant_id)
        _emit_json(res.to_dict())
    else:
        _emit_json(header.to_dict())
    return 0


def _cmd_privacy_risk(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    report = assess_privacy_risk(
        rows,
        quasi_identifiers=tuple(args.qi),
        sensitive_columns=tuple(args.sensitive or ()),
        min_k=args.min_k,
        min_l=args.min_l,
    )
    _emit_json(report.to_dict())
    if args.fail_on_violation and report.status == "FAIL":
        return 2
    return 0


def _cmd_cohort(args: argparse.Namespace) -> int:
    rows = _read_records(args.input)
    criteria = json.loads(Path(args.criteria).read_text(encoding="utf-8"))
    res = build_cohort(rows, criteria, cohort_id=args.cohort_id, patient_field=args.patient_field)
    _emit_json(res.to_dict())
    return 0


def _cmd_fhir_to_omop(args: argparse.Namespace) -> int:
    payload = json.loads(_read_text(args.input))
    concept_map = json.loads(Path(args.concept_map).read_text(encoding="utf-8")) if args.concept_map else None
    ds = fhir_to_omop(payload, concept_map=concept_map)
    _emit_json(ds.to_dict())
    return 0


def _cmd_bulk_fhir_to_omop(args: argparse.Namespace) -> int:
    concept_map = json.loads(Path(args.concept_map).read_text(encoding="utf-8")) if args.concept_map else None
    report = stream_fhir_ndjson_to_omop_dir(
        args.inputs,
        args.output_dir,
        concept_map=concept_map,
        chunk_size=args.chunk_size,
    )
    _emit_json(report.to_dict())
    return 0


def _cmd_multimodal_deid(args: argparse.Namespace) -> int:
    payload = json.loads(_read_text(args.input))
    if not isinstance(payload, dict):
        raise ValueError("multimodal-deid input must be a JSON object")
    pkg = run_multimodal_deid_pipeline(
        secret=args.secret,
        tenant_id=args.tenant_id,
        structured_records=payload.get("structured_records", ()),
        clinical_notes=payload.get("clinical_notes", ()),
        dicom_assets=payload.get("dicom_assets", ()),
        edf_assets=payload.get("edf_assets", ()),
        policy=args.policy,
        text_mode=args.text_mode,
        chunk_notes=not args.no_chunk,
        quasi_identifiers=tuple(args.qi or ()),
        sensitive_columns=tuple(args.sensitive or ()),
        min_k=args.min_k,
        min_l=args.min_l,
        package_id=args.package_id,
    )
    _emit_json(pkg.to_dict())
    if args.fail_on_violation and pkg.privacy_risk is not None and pkg.privacy_risk.status == "FAIL":
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="unicare-align",
        description="Portable, deterministic healthcare data processing CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ver = sub.add_parser("version", help="Print package, engine, and schema metadata")
    p_ver.set_defaults(func=_cmd_version)

    p_sch = sub.add_parser("schemas", help="List or print bundled JSON Schema contracts")
    p_sch.add_argument("--name", help="Schema name (with or without .json)")
    p_sch.set_defaults(func=_cmd_schemas)

    p_hl7 = sub.add_parser("hl7-to-fhir", help="Convert an HL7 v2 message to FHIR R4 resources")
    p_hl7.add_argument("input", help="Path to HL7 v2 file or '-' for stdin")
    p_hl7.add_argument("--profile", default=RECOMMENDED_PROFILES["parsing"], help="Parsing profile (default: fhir-r4-v2)")
    p_hl7.add_argument("--default-timezone", default=None, help="Timezone offset for naive HL7 datetimes (e.g. +08:00)")
    p_hl7.add_argument("--bundle", choices=SUPPORTED_BUNDLE_TYPES, default=None, help="Wrap output in a FHIR R4 Bundle")
    p_hl7.add_argument("--ndjson", action="store_true", help="Emit FHIR NDJSON (one resource per line)")
    p_hl7.set_defaults(func=_cmd_hl7_to_fhir)

    p_std = sub.add_parser("standardize", help="Standardize JSON/JSONL records")
    p_std.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_std.add_argument("--format-profile", default=RECOMMENDED_PROFILES["batch"], help="Format profile (default: iso8601-v2)")
    p_std.set_defaults(func=_cmd_standardize)

    p_prof = sub.add_parser("profile", help="Run streaming dataset quality profiling")
    p_prof.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_prof.add_argument("--spec", required=True, help="Path to DatasetQualitySpec JSON file")
    p_prof.add_argument("--now", default=None, help="Explicit ISO-8601 reference timestamp for freshness")
    p_prof.add_argument("--strict-determinism", action="store_true", help="Fail if freshness is configured without --now")
    p_prof.set_defaults(func=_cmd_profile)

    p_drift = sub.add_parser("drift", help="Build drift baselines or check observed batches")
    drift_sub = p_drift.add_subparsers(dest="drift_command", required=True)

    p_db = drift_sub.add_parser("baseline", help="Build a BaselineProfile JSON from reference rows")
    p_db.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_db.add_argument("--profile-id", default="baseline-v1")
    p_db.add_argument("--numeric", action="append", default=[])
    p_db.add_argument("--categorical", action="append", default=[])
    p_db.add_argument("--unmapped", action="append", default=[])
    p_db.set_defaults(func=_cmd_drift_baseline)

    p_dc = drift_sub.add_parser("check", help="Compare observed rows against a BaselineProfile JSON")
    p_dc.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_dc.add_argument("--baseline", required=True, help="Path to BaselineProfile JSON file")
    p_dc.add_argument("--fail-on-alert", action="store_true", help="Exit with code 2 when drift status is ALERT")
    p_dc.set_defaults(func=_cmd_drift_check)

    p_ucum = sub.add_parser("ucum", help="Convert clinical/physical values between UCUM units")
    p_ucum.add_argument("value", type=float, help="Numeric value to convert")
    p_ucum.add_argument("from_unit", help="Source unit (UCUM code or common clinical alias)")
    p_ucum.add_argument("to_unit", help="Target unit (UCUM code or common clinical alias)")
    p_ucum.add_argument("--molar-mass", type=float, default=None, help="Molar mass (g/mol) for mass <-> molar concentration")
    p_ucum.add_argument("--round", type=int, default=None, help="Optional decimal places to round to")
    p_ucum.set_defaults(func=_cmd_ucum)

    p_link = sub.add_parser("link", help="Run deterministic EMPI record linkage over JSON/JSONL records")
    p_link.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_link.set_defaults(func=_cmd_link)

    p_tl = sub.add_parser("timeline", help="Assemble deterministic patient timelines and episodes")
    p_tl.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_tl.add_argument("--gap-hours", type=float, default=72.0, help="Episode inactivity gap in hours (default: 72)")
    p_tl.set_defaults(func=_cmd_timeline)

    p_vc = sub.add_parser("validate-contract", help="Validate a JSON payload against a named wire contract")
    p_vc.add_argument("contract", choices=sorted(WIRE_VALIDATORS), help="Wire contract name")
    p_vc.add_argument("input", help="Path to JSON file or '-' for stdin")
    p_vc.set_defaults(func=_cmd_validate_contract)

    p_av1 = sub.add_parser("audit-v1", help="Audit a {domain: profile} JSON map for v1.0.0 readiness")
    p_av1.add_argument("input", help="Path to JSON file or '-' for stdin")
    p_av1.add_argument("--strict", action="store_true", help="Exit with code 2 if any legacy compat profile is present")
    p_av1.set_defaults(func=_cmd_audit_v1)

    p_dt = sub.add_parser("deid-text", help="Deterministically redact PII/PHI spans from clinical free text")
    p_dt.add_argument("input", help="Path to text file or '-' for stdin")
    p_dt.add_argument("--mode", choices=("placeholder", "hmac"), default="placeholder")
    p_dt.add_argument("--secret", default=None, help="HMAC secret (required for --mode hmac)")
    p_dt.add_argument("--tenant-id", default=None, help="Tenant scope (required for --mode hmac)")
    p_dt.add_argument("--keep-dates", action="store_true", help="Do not redact calendar dates")
    p_dt.add_argument("--custom-term", action="append", default=[], help="Additional exact term to redact")
    p_dt.set_defaults(func=_cmd_deid_text)

    p_ct = sub.add_parser("chunk-text", help="Split clinical note into section-aware provenance chunks")
    p_ct.add_argument("input", help="Path to text file or '-' for stdin")
    p_ct.add_argument("--record-id", required=True, help="Source record identifier for provenance")
    p_ct.add_argument("--max-chars", type=int, default=512)
    p_ct.add_argument("--overlap-chars", type=int, default=64)
    p_ct.set_defaults(func=_cmd_chunk_text)

    p_fa = sub.add_parser("fairness-audit", help="Audit subgroup representation, missingness disparity, and label skew")
    p_fa.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_fa.add_argument("--group", action="append", required=True, help="Subgroup column(s) to audit")
    p_fa.add_argument("--feature", action="append", default=[], help="Feature column(s) for missingness disparity")
    p_fa.add_argument("--label", default=None, help="Optional binary label column")
    p_fa.add_argument("--fail-on-alert", action="store_true", help="Exit with code 2 when audit status is ALERT")
    p_fa.set_defaults(func=_cmd_fairness_audit)

    p_cda = sub.add_parser("cda-to-fhir", help="Parse HL7 CDA / China EMR XML into FHIR R4 Patient + Composition")
    p_cda.add_argument("input", help="Path to CDA XML file or '-' for stdin")
    p_cda.set_defaults(func=_cmd_cda_to_fhir)

    p_dcm = sub.add_parser("dicom-inspect", help="Inspect or de-identify a DICOM Part 10 metadata header")
    p_dcm.add_argument("input", help="Path to DICOM .dcm file")
    p_dcm.add_argument("--deid", action="store_true", help="Emit deterministically de-identified header tags")
    p_dcm.add_argument("--secret", default=None)
    p_dcm.add_argument("--tenant-id", default=None)
    p_dcm.set_defaults(func=_cmd_dicom_inspect)

    p_pr = sub.add_parser("privacy-risk", help="Assess k-anonymity and l-diversity re-identification risk")
    p_pr.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_pr.add_argument("--qi", action="append", required=True, help="Quasi-identifier column(s)")
    p_pr.add_argument("--sensitive", action="append", default=[], help="Sensitive column(s) for l-diversity")
    p_pr.add_argument("--min-k", type=int, default=5)
    p_pr.add_argument("--min-l", type=int, default=2)
    p_pr.add_argument("--fail-on-violation", action="store_true", help="Exit with code 2 when status is FAIL")
    p_pr.set_defaults(func=_cmd_privacy_risk)

    p_coh = sub.add_parser("cohort", help="Apply declarative cohort inclusion/exclusion rules with CONSORT funnel")
    p_coh.add_argument("input", help="Path to JSON/JSONL file or '-' for stdin")
    p_coh.add_argument("--criteria", required=True, help="Path to JSON array of CohortCriterion objects")
    p_coh.add_argument("--cohort-id", default="cohort-v1")
    p_coh.add_argument("--patient-field", default="patient_id")
    p_coh.set_defaults(func=_cmd_cohort)

    p_omop = sub.add_parser("fhir-to-omop", help="Map FHIR R4 Bundle/resources to OMOP CDM v5.4 tables")
    p_omop.add_argument("input", help="Path to FHIR JSON file or '-' for stdin")
    p_omop.add_argument("--concept-map", default=None, help="Optional JSON map of code -> OMOP concept_id")
    p_omop.set_defaults(func=_cmd_fhir_to_omop)

    p_bomop = sub.add_parser(
        "bulk-fhir-to-omop",
        help="Stream FHIR Bulk Data ($export) NDJSON file(s) or directory into OMOP CDM v5.4 NDJSON tables",
    )
    p_bomop.add_argument("inputs", nargs="+", help="One or more FHIR .ndjson files or directories")
    p_bomop.add_argument("--output-dir", required=True, help="Directory to write per-table OMOP .ndjson files")
    p_bomop.add_argument("--concept-map", default=None, help="Optional JSON map of code -> OMOP concept_id")
    p_bomop.add_argument("--chunk-size", type=int, default=5000, help="Streaming chunk size (default: 5000)")
    p_bomop.set_defaults(func=_cmd_bulk_fhir_to_omop)

    p_mm = sub.add_parser(
        "multimodal-deid",
        help="Run unified structured + clinical text + DICOM de-identification and compliance packaging",
    )
    p_mm.add_argument("input", help="Path to multimodal JSON bundle or '-' for stdin")
    p_mm.add_argument("--tenant-id", required=True, help="Tenant scope for deterministic pseudonyms & UIDs")
    p_mm.add_argument("--secret", required=True, help="HMAC secret (minimum 16 bytes)")
    p_mm.add_argument("--policy", default="pipl-clinical", help="Structured deid policy (pipl-clinical|hipaa-safe-harbor)")
    p_mm.add_argument("--text-mode", choices=("placeholder", "hmac"), default="placeholder")
    p_mm.add_argument("--no-chunk", action="store_true", help="Disable section-aware RAG chunking of notes")
    p_mm.add_argument("--qi", action="append", default=[], help="Quasi-identifier column(s) for post-deid privacy risk")
    p_mm.add_argument("--sensitive", action="append", default=[], help="Sensitive column(s) for l-diversity")
    p_mm.add_argument("--min-k", type=int, default=5)
    p_mm.add_argument("--min-l", type=int, default=2)
    p_mm.add_argument("--package-id", default="multimodal-deid-v1")
    p_mm.add_argument("--fail-on-violation", action="store_true", help="Exit with code 2 if post-deid privacy risk is FAIL")
    p_mm.set_defaults(func=_cmd_multimodal_deid)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
