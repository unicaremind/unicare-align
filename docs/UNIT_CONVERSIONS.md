# Unit conversions

## Scalar helpers

`convert_temperature`, `convert_weight`, `convert_volume` and `convert_height`
convert one value. Units are trimmed and case-insensitive; unknown pairs return
the value unchanged. Factors match the UniCareOS host: lb→kg 0.453592,
oz→g 28.3495, in→cm 2.54, ft→cm 30.48, fl oz→ml 29.5735, cup→ml 236.588.
They are processing helpers, not clinical or dosing validation.

## Vital-sign records: `standardize_vitals(record, *, profile=...)`

Converts `temperature`/`temperature_unit` (Fahrenheit → `celsius`),
`weight`/`weight_unit` (lb, lbs, pounds → `kg`) and `height`/`height_unit`
(in, inches, ft, feet → `cm`). A vital is considered only when both fields are
present. Returns `VitalsResult(record, conversions, issues)`: a shallow copy,
`{field: 1}` per converted vital, and (v2) the vitals left unchanged because
their value is unusable.

Laboratory results, physiologic plausibility ranges and quality flags are not
handled here. They depend on governed clinical tables and stay with the host.

### Profile `unicareos-units-v1` (rules `units-legacy-0.1.0`, default)

Reproduces the UniCareOS `UnitMapper.convert_record` vital path, gaps included,
so a host can switch to the engine without changing output:

- The unit is lowercased but **not trimmed** before matching, so `" F "` is left
  as it is (the host's own scalar helpers do trim).
- A value that `float()` rejects **raises** (`None` → `TypeError`, `"bad"` →
  `ValueError`) as soon as both fields are present, even when the unit is
  unknown. Vitals are processed in the order temperature, weight, height, so a
  failure stops before the later ones.
- Booleans convert as 0/1, and `"NaN"`/`"Infinity"` convert to nonfinite floats.

### Profile `units-v2` (rules `units-0.2.0`)

The corrected record path, selected explicitly:

- The unit is trimmed and lowercased, as in the scalar helpers.
- `None`, booleans, non-numeric values and nonfinite values (`NaN`, `±inf`,
  values that overflow to infinity) are **left unchanged and reported** in
  `issues` as `null`, `non_numeric` or `nonfinite`. Nothing raises, and nothing
  unusable is converted. What an issue means (a quality flag, a rejection) is the
  caller's decision.

## `standardize_units(record)`

The original record helper, kept unchanged for replay compatibility of
`standardize_batch`: it trims units and skips values `float()` rejects, but
converts booleans and nonfinite values. New callers should use
`standardize_vitals` with an explicit profile.
