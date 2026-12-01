# Wire validation guarantees

Processing results and semantic handoffs (0.2.0 and 0.3.0) now validate their
complete declared JSON shape before deserialization and after serialization.
Readers reject unknown/missing fields, wrong nested container/scalar types,
invalid enum values, nonnumeric/boolean/out-of-range quality scores, non-string
metadata and array members. No reader coerces invalid values into strings or
numbers, and no missing nested field is replaced by a fabricated default.

All wire helpers require finite JSON values, string object keys and acyclic
containers, including otherwise unconstrained snapshot data and rejected records.
A Python tuple/set, NaN/infinity, cycle or excessive nesting raises ValueError.
The canonical JSON helper enforces these constraints too. Valid JSON values
retain their types through round trips. Batch digest/status checks remain intact.

Compatibility: no schema or identity version changes. These checks implement
existing declared wire shapes and model invariants. Archived 0.2.0 handoffs may
retain a nonempty legacy schema reference; 0.3.0 requires a SHA-256 schema digest.
Processing-result schema digests continue to require SHA-256 as their model and
previous reader already did. Required identity strings also retain the existing
nonblank model expectation. Metadata values and quality issue strings may be empty.

The tests run Draft 2020-12 JSON Schema validation for both versions and compare
malformed structural cases with the dependency-free runtime checks. Wire shape
acceptance is not a signature, authorization decision or proof of source/output
semantic equivalence. Processing results do not carry enough information to
recompute their replay key or validate all rejected indices across multiple
stages; hosts must retain the original input, pipeline and configuration.
Additional processing status/lineage invariants require a separately versioned
contract and are not inferred by these readers.
