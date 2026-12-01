from datetime import datetime, timezone
import json
import pytest

from unicare_align import (
    ColumnQualitySpec,
    ConsistencyRule,
    DatasetQualitySpec,
    QualityAccumulator,
    QualityProfiler,
    hl7v2_to_fhir,
    parse_hl7v2,
)
from unicare_align.cli import main as cli_main


def test_quality_accumulator_matches_profiler_and_supports_partition_merge():
    spec = DatasetQualitySpec(
        columns=(
            ColumnQualitySpec("patient_id", required=True, unique=True),
            ColumnQualitySpec("glucose", min_value=2.0, max_value=30.0),
            ColumnQualitySpec("code", pattern=r"[A-Z]\d{2}"),
        ),
        freshness_column="ts",
        freshness_threshold_seconds=3600,
        consistency_rules=(
            ConsistencyRule.from_dict({
                "if": {"field": "status", "op": "eq", "value": "discharged"},
                "then": {"field": "discharge_date", "op": "not_null"},
                "description": "discharged needs discharge_date",
            }),
        ),
    )
    rows = [
        {"patient_id": "P1", "glucose": 5.4, "code": "E11", "ts": "2026-11-15T00:00:00Z", "status": "discharged", "discharge_date": "2026-11-15"},
        {"patient_id": "P2", "glucose": 35.0, "code": "bad", "ts": "2026-11-15T00:30:00Z", "status": "discharged", "discharge_date": None},
        {"patient_id": "P1", "glucose": 6.1, "code": "I10", "ts": "2026-11-15T00:15:00Z", "status": "active", "discharge_date": None},
        {"patient_id": "", "glucose": "nan_str", "code": None, "ts": None, "status": "active", "discharge_date": None},
    ]
    now = datetime(2026, 11, 15, 0, 45, tzinfo=timezone.utc)

    expected = QualityProfiler().profile(rows, spec, now=now, strict_determinism=True)

    # Single streaming accumulator fed in chunks
    single = QualityAccumulator(spec)
    single.update(rows[:2]).update(rows[2:])
    assert single.finalize(now=now, strict_determinism=True) == expected

    # Two independent partition accumulators merged together
    part_a = QualityAccumulator(spec).update(rows[:2])
    part_b = QualityAccumulator(spec).update(rows[2:])
    assert part_a.merge(part_b).finalize(now=now, strict_determinism=True) == expected


def test_hl7v2_fhir_r4_maps_obx8_nte_and_dg1_without_touching_v1():
    msg = "\r".join([
        "MSH|^~\\&|HIS|HOSP|ALIGN|HOSP|20261114083000+0800||ADT^A01|MSG-1|P|2.5",
        "PID|1||P1001^^^HOSP^MR||Doe^Jane||19880512|F",
        "PV1|1|I|||||||||||||||||V2001",
        "OBX|1|NM|2339-0^Glucose^LN||18.5|mmol/L^mmol/L^UCUM|3.9-6.1|HH|||F|||20261114082500+0800",
        "NTE|1|L|Critical hyperglycemia\\.br\\Notified attending physician",
        "DG1|1|I10|E11.9^Type 2 diabetes mellitus without complications^I10||20261114083000+0800|A",
    ])
    parsed = parse_hl7v2(msg)
    v2 = hl7v2_to_fhir(parsed, profile="fhir-r4-v2", default_timezone="+08:00")
    by_type = {r["resourceType"]: r for r in v2}

    obs = by_type["Observation"]
    assert obs["interpretation"][0]["coding"][0]["code"] == "HH"
    assert obs["interpretation"][0]["coding"][0]["display"] == "Critical high"
    assert obs["note"] == [{"text": "Critical hyperglycemia\nNotified attending physician"}]

    cond = by_type["Condition"]
    assert cond["subject"] == {"reference": "Patient/P1001"}
    assert cond["encounter"] == {"reference": "Encounter/V2001"}
    assert cond["code"]["coding"][0]["system"] == "http://hl7.org/fhir/sid/icd-10"
    assert cond["code"]["coding"][0]["code"] == "E11.9"
    assert cond["recordedDate"] == "2026-11-14T08:30:00+08:00"

    # Legacy compatibility profile must remain untouched (no Condition, no interpretation/note)
    v1 = hl7v2_to_fhir(parsed, profile="unicareos-standardization-v1")
    assert all(r["resourceType"] != "Condition" for r in v1)


def test_cli_subcommands_end_to_end(tmp_path, capsys):
    assert cli_main(["version"]) == 0
    ver_out = json.loads(capsys.readouterr().out)
    assert ver_out["package"] == "unicare-align"
    assert "processing-result-0.3.0" in ver_out["schemas"]

    assert cli_main(["schemas", "--name", "processing-result-0.3.0"]) == 0
    sch_out = json.loads(capsys.readouterr().out)
    assert sch_out["properties"]["contract_version"]["const"] == "processing-result-0.3.0"

    hl7_file = tmp_path / "msg.hl7"
    hl7_file.write_text(
        "MSH|^~\\&|HIS|HOSP|ALIGN|HOSP|20261114||ADT^A01|M1|P|2.5\r"
        "PID|1||P1||Doe^Jane||19880512|F\r"
        "DG1|1|I10|E11.9^T2DM^I10||20261114|A\r",
        encoding="utf-8",
    )
    assert cli_main(["hl7-to-fhir", str(hl7_file)]) == 0
    fhir_out = json.loads(capsys.readouterr().out)
    assert any(r["resourceType"] == "Condition" for r in fhir_out)

    # Drift baseline + check with --fail-on-alert
    ref_file = tmp_path / "ref.json"
    ref_file.write_text(json.dumps([{"glucose": 5.0 + i * 0.1} for i in range(20)]), encoding="utf-8")
    baseline_file = tmp_path / "baseline.json"
    assert cli_main(["drift", "baseline", str(ref_file), "--numeric", "glucose"]) == 0
    baseline_file.write_text(capsys.readouterr().out, encoding="utf-8")

    bad_file = tmp_path / "drifted.json"
    bad_file.write_text(json.dumps([{"glucose": 100.0 + i} for i in range(20)]), encoding="utf-8")
    rc = cli_main(["drift", "check", str(bad_file), "--baseline", str(baseline_file), "--fail-on-alert"])
    assert rc == 2
    drift_out = json.loads(capsys.readouterr().out)
    assert drift_out["status"] == "ALERT"
