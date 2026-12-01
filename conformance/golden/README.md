# Cross-Language Golden Test Corpus

`conformance/golden/vectors_v1.json` contains deterministic, language-agnostic
conformance test vectors for `unicare-align`. Any alternative runtime
implementation (e.g., Rust, Go, TypeScript, Java) can execute these vectors and
verify byte-for-byte / value-for-value parity against the Python reference
implementation.

## Coverage

- `canonical_digest`: Canonical JSON serialization and SHA-256 digest stability
  (key ordering, nested structures, Unicode preservation).
- `ucum`: UCUM unit canonicalization, linear dimensional conversion, affine
  temperature conversion, and stoichiometric mass-to-molar concentration
  conversion with explicit `molar_mass_g_per_mol`.
- `deid`: Deterministic HMAC-SHA256 pseudonymization, deterministic patient
  date-shift offset calculation, and date shifting.
- `patient_grouped_split`: Deterministic SHA-256 patient-level train/val/test
  assignment with zero patient leakage.
- `hl7v2_fhir_r4_v2`: End-to-end HL7 v2 (`PID`, `PV1`, `OBR`, `OBX`, `NTE`,
  `DG1`, `ORC`, `RXE`) to FHIR R4 resource mapping under profile `fhir-r4-v2`.
- `drift_metrics`: Deterministic Population Stability Index (PSI) and
  Jensen-Shannon Divergence (JSD).
