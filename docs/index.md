# UniCare Align

**Portable, deterministic, zero-dependency healthcare AI data governance processing core.**

`unicare-align` (`Python >= 3.11`, `dependencies = []`) provides deterministic clinical data parsing, standardization, quality profiling, privacy governance, drift auditing, cohort construction, and OMOP/FHIR mapping — designed for reproducible healthcare AI pipelines and multi-site clinical research.

## Install

```bash
pip install unicare-align

# Optional PyArrow columnar bridge
pip install "unicare-align[arrow]"
```

## Core Capabilities

- **Clinical Interoperability**: HL7 v2 (`ORU`/`ADT`/`ORM` with ordered OBX/NTE, AL1, PR1) → FHIR R4, CDA XML → FHIR Composition, FHIR Bundle & NDJSON streaming, OMOP CDM v5.4 mapper (`fhir_to_omop`), and pure-Python DICOM Part 10 header parser + PS3.15 UID remapping.
- **Standardization & Units**: ISO 8601 datetime profiles, UCUM unit canonicalization & conversion, and `Decimal`-exact lab unit conversion with externally injectable `LabConversionTable` and auditable receipts.
- **Privacy & De-Identification**: Structured HIPAA Safe Harbor & China PIPL clinical de-identification (HMAC-SHA256 pseudonyms, deterministic date shifts), unstructured Chinese/English clinical text de-identification (GB 11643-1999 checksum-verified ID cards), and $k$-anonymity / $l$-diversity risk auditing & suppression.
- **Healthcare AI Governance**: Streaming constant-memory `QualityAccumulator`, numeric PSI & categorical JSD drift detection (including multi-site baseline comparison), EMPI probabilistic record linkage, leakage-free patient timelines, CONSORT cohort attrition funnel, subgroup fairness auditing, patient-grouped splits, and canonical `DatasetManifest` digests.
- **Cross-Language Determinism**: Byte-for-byte canonical JSON/SHA-256 digests verified across Python and independent zero-dependency Node.js (`conformance/golden/verify_golden.mjs`) against `conformance/golden/vectors_v1.json`.

## Quickstart

```python
from unicare_align import (
    QualityAccumulator,
    build_dataset_manifest,
    patient_grouped_split,
)

rows = [
    {"record_id": "R1", "patient_id": "P1", "hba1c": 7.2, "site": "A"},
    {"record_id": "R2", "patient_id": "P1", "hba1c": 7.4, "site": "A"},
    {"record_id": "R3", "patient_id": "P2", "hba1c": 6.1, "site": "B"},
]

acc = QualityAccumulator()
acc.update_batch(rows)
quality = acc.finalize()

split = patient_grouped_split(rows, group_field="patient_id", seed="demo-v1")
manifest = build_dataset_manifest(
    dataset_id="diabetes-demo",
    records=rows,
    split_result=split,
    quality_profile=quality,
)
print(manifest.manifest_digest)
```
