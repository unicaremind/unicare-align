# Processing identity migration

`processing-result-0.3.0`, engine `0.2.0`, package `0.2.0.dev1`.

`schema_digest` is SHA-256 of canonical JSON containing:
- `identity_version: profile-schema-1`;
- the supplied `Pipeline.schema` document, including any authoritative schema ID/version;
- ordered stages, each with its name and all `FieldSpec` attributes.

An empty schema/profile is explicitly hashed as empty; it is not evidence of an
external schema approval. The engine validates FieldSpec rules only. Supplying a
JSON Schema document binds identity; it does not run a JSON Schema validator.
Configuration is not included in this digest.

`replay_key` hashes a canonical JSON object containing `processing-replay-2`,
contract version, engine version, input content digest, pipeline version,
schema digest and configuration digest. Identical schema key orderings preserve
identity. Rule changes, profile order, schema content, configuration, pipeline
version or engine version invalidate replay reuse. All result statuses use the
same identity calculation. Hosts namespace cached results by tenant and retain
the input reference separately; this content key grants no cross-tenant access.

Transform/quality callable bytecode is deliberately not hashed. Owners MUST bump
`Pipeline.version` when callable semantics or external governed rules change.
Provider results must be supplied as immutable versioned inputs/configuration.

## Compatibility and rollback

Readers retain `processing-result-0.2.0` and `semantic-handoff-0.2.0` support.
New processing results emit 0.3.0; new handoffs propagate the processing identity
version. Archived 0.2.0 results keep their configuration-derived schema digest
and original replay key. Never relabel them as 0.3.0: the old receipt does not
contain enough information to reconstruct a profile/schema identity.

Migration is replay-from-source with the original configuration and an explicitly
bound Pipeline schema/profile, yielding a new receipt. There is no fabricated
upcaster. Consumers must deploy dual readers before switching producers; rollback
selects the previous producer and its separate cache namespace. No historical
receipts are rewritten. 0.2.0 reading has no removal date scheduled.
