# Input parsing and HL7 v2 → FHIR

| Function | Purpose |
|---|---|
| `detect_format(source_format, data)` | explicit format, else sniff `hl7` (`MSH|`), `json`, `csv` |
| `parse_payload(format, data)` | `(parsed_data, records)` for `json`, `csv`, `hl7` |
| `parse_hl7v2(raw)` | segments of `|`-separated fields; CR, LF or CRLF terminators |
| `parse_csv_records(text)` | header-row CSV, values stay strings |
| `records_from_json(data)` | records from a list, `{"records": [...]}` or one object |
| `validate_parsed(format, parsed)` | MSH and PID for HL7, one record otherwise |
| `hl7v2_to_fhir(parsed)` | Patient (PID), Encounter (first PV1), Observation per OBX |
| `records_to_fhir_observations(records)` | one Observation per JSON/CSV record |
| `transform_to_target(source, target, parsed)` | `fhir`, `json` or `csv` output |
| `validate_fhir_structure(resource)` | minimum structure only — not FHIR validation |

## Profile `unicareos-standardization-v1` (rules `standardization-legacy-0.1.0`)

Reproduces the UniCareOS standardization workflow helpers output for output.
These gaps against HL7 v2 and FHIR R4 are reproduced on purpose and are the
scope of a later corrected profile:

- `Patient.gender` is PID-8 lowercased (`m`, `f`), not a FHIR code (`male`, `female`).
- `Patient.birthDate` is raw PID-7 (`19800102`), not `YYYY-MM-DD`.
- Observations carry a non-FHIR `unit` key and always `valueString`, never `valueQuantity`.
- OBX-3 `^Note` yields an empty code; only an empty OBX-3 falls back to `obs-N`.
- Fields are split on `|` only: MSH-2 encoding characters, repetitions (`~`) and
  escape sequences are not interpreted.
- The Observation coding system is always LOINC, whatever OBX-3 declares.

## Profile `fhir-r4-v2` (rules `standardization-fhir-r4-0.2.0`)

The corrected mapping, selected explicitly with `profile="fhir-r4-v2"` on
`hl7v2_to_fhir`, `records_to_fhir_observations` or `transform_to_target`.
Separators come from MSH-2; repetitions, components and the escapes `\F\ \S\
\T\ \R\ \E\ \.br\` are honoured (other escapes stay as text; the field
separator must be `|`).

| Output | Source | Rule |
|---|---|---|
| `Patient.identifier[]` | PID-3, every repetition | value, `type` from CX-5 (v2-0203), `assigner.display` from CX-4 |
| `Patient.id` | first identifier | as is when it is a valid FHIR id, else `patient-<sha256 prefix>` |
| `Patient.name[]` | PID-5, every repetition | family, given (+ middle), suffix, prefix; empty parts omitted |
| `Patient.gender` | PID-8 | M/F/O/A/N/U (Table 0001), GB/T 2261.1 `1`/`2`/`0`/`9`, `男`/`女`; other → `unknown`; empty → omitted |
| `Patient.birthDate` | PID-7 | `YYYY`, `YYYY-MM` or `YYYY-MM-DD` at the precision sent; invalid → omitted |
| `Encounter.class` | PV1-2 | I→IMP, O→AMB, E→EMER, P→PRENC (v3-ActCode); else NullFlavor `UNK` |
| `Encounter.status` | MSH-9 trigger | A01/A02/A04/A06/A07/A13 in-progress, A03 finished, A05 planned, A11 cancelled; else `unknown` |
| `Encounter.period` | PV1-44 / PV1-45 | dateTime rules below |
| `Observation.status` | OBX-11 | F final, C corrected, P/R preliminary, X cancelled, D/W entered-in-error; else `unknown` (never assumed final) |
| `Observation.code` | OBX-3 | LN → LOINC, SCT/SNM → SNOMED CT, I10 → ICD-10; other systems keep the code without a system |
| `Observation.value[x]` | OBX-2 / OBX-5 / OBX-6 | NM → `valueQuantity`; SN with `<`,`>`,`<=`,`>=` → `valueQuantity.comparator`; CE/CWE/CNE → `valueCodeableConcept`; DT/DTM/TS → `valueDateTime`; anything else or unparseable → `valueString` |
| `Quantity` unit | OBX-6 | `unit` from text or code; `system`/`code` only when the coding system is UCUM |
| `Observation.effectiveDateTime` | OBX-14 | dateTime rules below |
| `Observation.referenceRange` | OBX-7 | `[{"text": ...}]` |

FHIR forbids a time without an offset. An HL7 date-time keeps its time only with
its own offset or with `default_timezone` (for example `"+08:00"`); otherwise it
is reduced to its date. FHIR `code` values have whitespace runs collapsed.

JSON/CSV records: LOINC only for `lab_loinc` (a `lab_code` keeps no system);
numeric `value`/`result` → `valueQuantity` (with `unit` when present), other text
→ `valueString`, empty → no value; `status` kept when it is a FHIR code, else
`unknown`.

Not mapped yet: OBX-8 interpretation, OBX-4 sub-ID grouping, NTE notes, OBR, ORC,
MSH-1 other than `|`, hex escapes. Numbers are Python `int`/`float`, so trailing
zeros (`5.40`) are not preserved; a host needing FHIR decimal precision should
serialize from the source text.

Conformance: `tests/test_fhir_conformance.py` (extra `conformance`) validates the
output with `fhir.resources` R4B models plus the required value sets for gender
and status, on hand-written messages and a seeded random corpus (over 6,000
resources). It also asserts that the compatibility profile fails the same
check, so the check is known to bite.

## Host responsibilities

Job envelopes, terminology mapping (the terminology service is the authority),
FHIR profile validation, persistence and event publication stay in the host.

## Acceptance boundary

UniCareOS `scripts/verify_data_engine_parsing.py` drives the actual legacy
activities (parse, validate, transform, HL7 parse, HL7 → FHIR) and compares this
profile on 6,063 synthetic cases (2,021 inputs × three target formats): zero
mismatches (`docs/data-engine/parsing-differential-evidence-20261108.json`).
The recorded run imported the activity module with a decorator-only Temporal
stand-in; the activity bodies under test do not use Temporal.
