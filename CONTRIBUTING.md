# Contributing to UniCare Align

By contributing, you agree that your contribution is provided under the
[Apache License 2.0](LICENSE), unless you state otherwise in the pull request
and the project maintainers accept the exception.

## Architectural boundaries

`unicare-align` is a **portable, deterministic, zero-runtime-dependency** data
processing core. Contributions must preserve these boundaries:

1. **Zero runtime dependencies** — `dependencies` in `pyproject.toml` must stay
   empty; keep third-party packages in optional test/conformance/dev extras.
2. **Deterministic and pure** — never read wall-clock time (`datetime.now()` /
   `time.time()`), environment variables, network sockets, or local files inside
   core processing functions. Time and external reference data must be passed
   in as explicit inputs.
3. **No host governance coupling** — do not introduce tenant authorization,
   Policy engines, Audit persistence, Temporal/NATS clients, database drivers,
   or clinical workflow decisions.
4. **Synthetic fixtures only** — never commit real PHI/PII, hospital exports,
   credentials, or proprietary terminology/ontology tables.
5. **Versioned contracts & profiles** — never silently alter the output of a
   frozen compatibility profile (`unicareos-*-v1`, `portable-v1`) or an existing
   wire schema (`schemas/*.json`). Add a new versioned profile or schema instead.

## Local checks before opening a PR

```bash
pip install -e ".[test,conformance]"
python -m pytest -q
```

Ensure no build artifacts (`build/`, `dist/`, `*.egg-info/`) are tracked in Git.
