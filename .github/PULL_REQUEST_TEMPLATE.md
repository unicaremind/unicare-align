## Summary
Describe what this PR changes and why.

## Checklist
- [ ] Zero runtime dependencies preserved (`dependencies = []` in `pyproject.toml`)
- [ ] All fixtures use **synthetic data only** (no real PHI/PII)
- [ ] Existing `unicareos-*-v1` compatibility profiles & legacy pin digests remain unbroken
- [ ] `python -m pytest -q` passes
- [ ] `node conformance/golden/verify_golden.mjs` passes (if touching golden contracts)
