"""End-to-end UniCare Align quickstart using synthetic healthcare data.

Run directly from the repository root:
    PYTHONPATH=src python3 examples/quickstart.py
or after `pip install unicare-align`:
    python3 examples/quickstart.py
"""

from __future__ import annotations

from datetime import datetime, timezone

from unicare_align import (
    ColumnQualitySpec,
    ConsistencyRule,
    DataEngine,
    DatasetQualitySpec,
    FieldSpec,
    Pipeline,
    PipelineStage,
    QualityProfiler,
    RECOMMENDED_PROFILES,
    Snapshot,
    hl7v2_to_fhir,
    parse_hl7v2,
    standardize_batch,
    standardize_vitals,
)


def main() -> None:
    # 1. HL7 v2 -> FHIR R4 using the recommended standard profile (fhir-r4-v2)
    sample_hl7 = "\r".join([
        "MSH|^~\\&|HIS|HOSP|ALIGN|HOSP|20261114083000+0800||ADT^A01|MSG-1|P|2.5",
        "PID|1||P1001^^^HOSP^MR||Doe^Jane||19880512|F",
        "PV1|1|O|||||||||||||||||V2001",
        "OBX|1|NM|2339-0^Glucose^LN||5.4|mmol/L^mmol/L^UCUM|3.9-6.1||||F|||20261114082500+0800",
    ])
    parsed = parse_hl7v2(sample_hl7)
    fhir_resources = hl7v2_to_fhir(
        parsed,
        profile=RECOMMENDED_PROFILES["parsing"],
        default_timezone="+08:00",
    )
    print(f"[1] HL7 v2 -> FHIR R4 ({RECOMMENDED_PROFILES['parsing']}): {len(fhir_resources)} resources")
    for res in fhir_resources:
        print(f"    - {res['resourceType']}/{res['id']}")

    # 2. Batch validation + format & unit standardization (iso8601-v2)
    raw_records = [
        {
            "patient_id": "P1001",
            "date": "2026-11-14T08:30:00+08:00",
            "gender": "F",
            "temperature": 98.6,
            "temperature_unit": "F",
            "status": "discharged",
            "discharge_date": "2026-11-15",
        },
        {
            "patient_id": "",  # rejected by required=True
            "date": "2026-11-14",
        },
    ]
    profile = (FieldSpec("patient_id", type="string", required=True, pattern=r".+"),)
    batch = standardize_batch(
        raw_records,
        profile=profile,
        format_profile=RECOMMENDED_PROFILES["batch"],
    )
    print(
        f"[2] Batch standardization ({batch.rules_version}): "
        f"status={batch.status}, accepted={len(batch.records)}, rejected={len(batch.rejected_records)}"
    )
    print(f"    - normalized record: {batch.records[0]}")

    # 3. Profiled vital-sign conversion (units-v2)
    vitals = standardize_vitals(
        {"temperature": 98.6, "temperature_unit": "F", "weight": 154.0, "weight_unit": "lb"},
        profile=RECOMMENDED_PROFILES["units"],
    )
    print(f"[3] Vitals ({RECOMMENDED_PROFILES['units']}): {vitals.record} (issues={vitals.issues})")

    # 4. Seven-dimension dataset quality profiling + consistency rules
    spec = DatasetQualitySpec(
        columns=(
            ColumnQualitySpec("patient_id", required=True, unique=True),
            ColumnQualitySpec("temperature", min_value=34.0, max_value=43.0),
        ),
        consistency_rules=(
            ConsistencyRule.from_dict({
                "if": {"field": "status", "op": "eq", "value": "discharged"},
                "then": {"field": "discharge_date", "op": "not_null"},
                "description": "discharged encounters must have a discharge_date",
            }),
        ),
    )
    quality = QualityProfiler().profile(
        list(batch.records),
        spec,
        now=datetime(2026, 11, 15, tzinfo=timezone.utc),
    )
    print(f"[4] Dataset quality: overall={quality.overall_score:.2f}, dimensions={quality.dimensions}")

    # 5. Deterministic DataEngine pipeline with stable replay_key
    engine = DataEngine()
    pipeline = Pipeline(
        version="quickstart-1.0.0",
        stages=(
            PipelineStage(
                name="standardize",
                transform=lambda rows: list(
                    standardize_batch(
                        rows,
                        profile=profile,
                        format_profile=RECOMMENDED_PROFILES["batch"],
                    ).records
                ),
            ),
        ),
    )
    result = engine.process(
        Snapshot(ref="synthetic://quickstart/1", data=raw_records),
        pipeline,
        configuration={"format_profile": RECOMMENDED_PROFILES["batch"]},
    )
    print(f"[5] DataEngine: status={result.status}, replay_key={result.replay_key[:16]}...")


if __name__ == "__main__":
    main()
