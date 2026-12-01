# UCUM Physical & Clinical Lab Unit Conversion (`unicare_align.ucum`)

`unicare_align.ucum` provides zero-dependency, deterministic unit
canonicalization and conversion aligned with UCUM (Unified Code for Units of
Measure) codes while preserving the `unicare-align` architectural boundary:

- **Pure physical & dimensional conversions** (mass, volume, length, time,
  temperature, pressure, substance, mass concentration, molar concentration,
  catalytic activity concentration) are computed directly without external
  tables.
- **Mass ↔ molar concentration conversions** (e.g. `mg/dL` ↔ `mmol/L` or
  `umol/L`) use pure stoichiometry (`g/L = mol/L * molar_mass_g_per_mol`) with
  an explicit caller-supplied `molar_mass_g_per_mol`. Analyte-to-molar-mass
  authority tables remain owned by the host terminology service.

## Quick Examples

```python
from unicare_align import canonicalize_ucum, convert_ucum, standardize_ucum_record

# Canonicalize common HIS/LIS aliases
assert canonicalize_ucum("μmol/l") == "umol/L"
assert canonicalize_ucum("mmHg") == "mm[Hg]"

# Pure dimensional lab concentration conversion
hb = convert_ucum(13.5, "g/dL", "g/L", round_digits=2)
assert hb.value == 135.0
assert hb.unit == "g/L"

# Stoichiometric conversion with caller-supplied molar mass (e.g. glucose = 180.156 g/mol)
glu = convert_ucum(90.0, "mg/dL", "mmol/L", molar_mass_g_per_mol=180.156, round_digits=3)
assert glu.value == 4.996

# Record-level conversion with provenance
rec = standardize_ucum_record(
    {"analyte": "glucose", "value": 90.0, "unit": "mg/dl"},
    target_unit="mmol/L",
    molar_mass_g_per_mol=180.156,
    round_digits=3,
)
```

## CLI Usage

```bash
python -m unicare_align ucum 90 mg/dL mmol/L --molar-mass 180.156 --round 3
```
