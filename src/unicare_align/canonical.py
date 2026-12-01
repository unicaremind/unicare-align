"""Contract-driven source -> canonical alignment.

``CanonicalTransformer`` compiles a mapping contract into per (entity, source table)
plans and turns one source row into canonical rows, each with per-field confidence
and design-time field lineage, plus a ``SourceRecordLink`` per row for record-level
provenance. It is pure: no files, database, network or clock. The contracts are
plain data supplied by the caller:

* ``mapping`` — ``{"version", "mappings": [{"rule_id", "source": {"table", "field"},
  "target": {"entity", "field"}, "transform", "sensitivity", "confidence",
  "decision_status"}], "table_qualifiers": {table_label: {key: value}}}``; only
  ``ACTIVE`` rules (a missing status counts as active) are compiled
* ``registry`` — ``{"registry_version", "tables": [{"table_label", "table",
  "business_key", "primary_key"}]}``
* ``canonical_schema`` — ``{"entities": [{"entity", "primary_id"}]}``, optionally
  extended (add-only) by ``schema_extension``
* ``primary_keys`` — how to derive an entity's id when no mapping rule hashes it:
  ``{(entity, table_label or None): HashKey(fields) | DirectKey(field)}``
* ``qualifier_columns`` — column names for table qualifiers (default: the key)
* ``verbs`` — extra named transforms ``{name: fn(value) -> value}``
* ``code_map`` / ``codebooks`` — code normalization tables
* ``validate_tenant`` — tenant check/normalizer; the default strips and rejects
  an empty tenant

Built-in transforms: ``direct``; ``hash:<label>`` (tenant-scoped surrogate key of the
value); ``hashkey:<a+b+...>`` (of several row fields, in order);
``code_normalize:<system>`` (``code_map`` hit -> high confidence, else the raw value
with ``check``); ``date``, ``datetime`` (``/`` accepted as a separator; a datetime
that does not parse falls back to its date); ``decimal``; ``int`` (integral decimals
such as ``"8.00"`` accepted, others raise); ``flag_to_bool`` (``"1"``);
``codebook:<name>`` (per-table vendor codebook, miss -> raw value with ``check``);
``json_collect`` (``a|b|c`` source columns -> one dict of the non-blank values,
numbers as Decimal); ``normalize_sex`` (GB/T 2261.1: 1 male, 2 female, 0/9 unknown).
A missing value yields ``None`` with confidence ``missing``; an unknown transform
raises ``ValueError``.

Extracted from UniCareOS (pinned in tests/test_canonical_legacy_pin.py): the host
keeps its mapping contracts, key specs and domain verbs and passes them in.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import datetime as _dt
from decimal import Decimal
import hashlib
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class FieldLineageRef:
    """Design-time lineage of one canonical field: the rule that maps it."""

    target_field: str
    source_table: str
    source_field: str
    rule_id: str
    transform: str
    confidence: str
    sensitivity: str | None = None
    registry_version: str = ""
    mapping_version: str = ""
    source_system: str = ""


@dataclass(frozen=True)
class CanonicalRow:
    entity: str
    canonical_id: str | None
    fields: dict[str, Any]
    field_confidence: dict[str, str]
    field_lineage: tuple[FieldLineageRef, ...] = ()


@dataclass(frozen=True)
class SourceRecordLink:
    tenant_id: str
    canonical_table: str
    canonical_id: str | None
    source_table: str
    source_pk: str | None
    registry_version: str
    mapping_version: str
    row_hash: str


@dataclass(frozen=True)
class EntityRows:
    rows: list[CanonicalRow] = field(default_factory=list)
    links: list[SourceRecordLink] = field(default_factory=list)


@dataclass(frozen=True)
class MappingRule:
    rule_id: str
    source_field: str
    target_field: str
    transform: str
    sensitivity: str | None = None
    confidence: str = ""


@dataclass(frozen=True)
class TransformPlan:
    entity: str
    source_table_label: str
    source_table_en: str
    rules: tuple[MappingRule, ...]
    qualifiers: dict[str, Any]


@dataclass(frozen=True)
class HashKey:
    """Entity id = surrogate key of these source fields, in order."""

    source_fields: tuple[str, ...]


@dataclass(frozen=True)
class DirectKey:
    """Entity id = this source field's value, as text."""

    source_field: str


def validate_tenant(tenant_id: Any) -> str:
    value = "" if tenant_id is None else str(tenant_id).strip()
    if not value:
        raise ValueError("tenant_id MUST NOT be empty")
    return value


def surrogate_key(tenant_id: Any, *parts: object, validate: Callable[[Any], str] = validate_tenant) -> str:
    """First 32 hex of SHA-256 over ``tenant|part|...``; ``None`` parts count as empty."""
    tenant = validate(tenant_id)
    payload = "|".join([tenant] + ["" if p is None else str(p) for p in parts])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def normalize_code(value: object, system: str, code_map: Mapping[tuple[str, str], str] | None = None) -> tuple[str, str]:
    """``(code, confidence)``: a ``code_map`` hit is ``high``, otherwise the raw value is ``check``."""
    text = "" if value is None else str(value)
    if code_map is not None:
        hit = code_map.get((system, text))
        if hit is not None:
            return hit, "high"
    return text, "check"


_SEX = {"1": "male", "2": "female", "0": "unknown", "9": "unknown"}


def normalize_sex(value: object) -> str:
    """GB/T 2261.1 sex code -> male / female / unknown (anything else is unknown)."""
    return _SEX.get("" if value is None else str(value).strip(), "unknown")


def parse_date(value: Any) -> _dt.date | None:
    text = str(value).strip()
    if not text:
        return None
    return _dt.date.fromisoformat(text.replace("/", "-")[:10])


def parse_datetime(value: Any) -> _dt.datetime | None:
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("/", "-")
    try:
        return _dt.datetime.fromisoformat(text)
    except ValueError:
        date = parse_date(text)
        if date is None:
            raise ValueError(f"unparseable datetime: {value!r}") from None
        return _dt.datetime.combine(date, _dt.time())


def _to_int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        value = value.strip()
    number = Decimal(str(value))
    if number != number.to_integral_value():
        raise ValueError(f"int transform: non-integer value {value!r}")
    return int(number)


class CanonicalTransformer:
    """Compile a mapping contract and transform source rows into canonical rows."""

    def __init__(
        self,
        *,
        mapping: Mapping[str, Any],
        registry: Mapping[str, Any],
        canonical_schema: Mapping[str, Any],
        code_map: Mapping[tuple[str, str], str] | None = None,
        source_system: str = "",
        codebooks: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
        schema_extension: Mapping[str, Any] | None = None,
        primary_keys: Mapping[tuple[str, str | None], HashKey | DirectKey] | None = None,
        qualifier_columns: Mapping[str, str] | None = None,
        verbs: Mapping[str, Callable[[Any], Any]] | None = None,
        validate_tenant: Callable[[Any], str] = validate_tenant,
    ) -> None:
        self._mapping = mapping
        self._registry = registry
        self._schema = canonical_schema
        if schema_extension:
            base_names = {e["entity"] for e in self._schema.get("entities", [])}
            for entity in schema_extension.get("entities", []):
                if entity["entity"] in base_names:
                    raise ValueError(f"schema extension may not redefine base entity: {entity['entity']!r}")
            self._schema = {**self._schema,
                            "entities": [*self._schema.get("entities", []), *schema_extension.get("entities", [])]}
        self._code_map = code_map
        self._codebooks = codebooks or {}
        self._primary_keys = dict(primary_keys or {})
        self._qualifier_columns = dict(qualifier_columns or {})
        self._verbs = dict(verbs or {})
        self._validate_tenant = validate_tenant
        self._source_system = source_system

        self.mapping_version = str(self._mapping.get("version", ""))
        # A registry "version" may be a data year range, so only registry_version counts.
        self.registry_version = str(self._registry.get("registry_version") or "")

        self._label2en = {t["table_label"]: t["table"] for t in self._registry["tables"]}
        self._quals = self._mapping.get("table_qualifiers", {})
        self.skipped_rules: list[tuple[str, str]] = []
        self._plans = self._compile_plans()
        self._schema_pk = {e["entity"]: e.get("primary_id", f"{e['entity']}_id") for e in self._schema["entities"]}
        self._table_meta = {t["table_label"]: t for t in self._registry["tables"]}

    # -- compilation ---------------------------------------------------------------

    def _compile_plans(self) -> list[TransformPlan]:
        grouped: dict[tuple[str, str], list[MappingRule]] = defaultdict(list)
        for rule in self._mapping["mappings"]:
            status = rule.get("decision_status", "ACTIVE")
            if status != "ACTIVE":
                self.skipped_rules.append((rule.get("rule_id", "?"), status))
                continue
            grouped[(rule["target"]["entity"], rule["source"]["table"])].append(MappingRule(
                rule["rule_id"], rule["source"]["field"], rule["target"]["field"],
                rule.get("transform") or "direct", rule.get("sensitivity"), rule.get("confidence", ""),
            ))
        return [
            TransformPlan(entity=entity, source_table_label=label,
                          source_table_en=self._label2en.get(label, label), rules=tuple(rules),
                          qualifiers=self._quals.get(label, {}))
            for (entity, label), rules in grouped.items()
        ]

    def list_plans(self) -> list[TransformPlan]:
        return list(self._plans)

    # -- transforms -----------------------------------------------------------------

    def _hash(self, tenant_id: Any, *parts: object) -> str:
        return surrogate_key(tenant_id, *parts, validate=self._validate_tenant)

    def _render(self, transform: str, value: Any, tenant_id: str, conf: dict[str, str], target_field: str) -> Any:
        if value is None:
            conf[target_field] = "missing"
            return None
        verb = transform or "direct"
        conf[target_field] = "high"
        if verb.startswith("hash:"):
            return self._hash(tenant_id, value)
        if verb.startswith("code_normalize:"):
            code, confidence = normalize_code(value, verb.split(":", 1)[1], self._code_map)
            conf[target_field] = confidence
            return code
        if verb == "date":
            return parse_date(value)
        if verb == "datetime":
            return parse_datetime(value)
        if verb == "decimal":
            return Decimal(str(value))
        if verb == "int":
            return _to_int(value)
        if verb == "flag_to_bool":
            return str(value) == "1"
        if verb == "normalize_sex":
            return normalize_sex(value)
        if verb == "direct":
            return value
        if verb in self._verbs:
            return self._verbs[verb](value)
        raise ValueError(f"unknown transform type: {verb!r}")

    def _render_codebook(self, transform: str, value: Any, conf: dict[str, str], target_field: str,
                         source_table_label: str) -> Any:
        if value is None:
            conf[target_field] = "missing"
            return None
        book = self._codebooks.get(source_table_label, {}).get(transform.split(":", 1)[1], {})
        mapped = book.get(str(value))
        if mapped is None:
            conf[target_field] = "check"
            return value
        conf[target_field] = "high"
        return mapped

    @staticmethod
    def _render_json_collect(source_spec: str, row: Mapping[str, Any], conf: dict[str, str],
                             target_field: str) -> dict[str, Any] | None:
        collected: dict[str, Any] = {}
        for column in source_spec.split("|"):
            column = column.strip()
            if not column:
                continue
            value = row.get(column)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            try:
                collected[column] = Decimal(str(value))
            except (ValueError, ArithmeticError):
                collected[column] = value
        if not collected:
            conf[target_field] = "missing"
            return None
        conf[target_field] = "high"
        return collected

    def _lineage(self, plan: TransformPlan, rule: MappingRule) -> FieldLineageRef:
        return FieldLineageRef(
            target_field=rule.target_field, source_table=plan.source_table_en, source_field=rule.source_field,
            rule_id=rule.rule_id, transform=rule.transform, confidence=rule.confidence,
            sensitivity=rule.sensitivity, registry_version=self.registry_version,
            mapping_version=self.mapping_version, source_system=self._source_system,
        )

    def transform_row(self, *, tenant_id: str, source_table: str, row: Mapping[str, Any]) -> EntityRows:
        """Canonical rows and source links for one source row (by table label or table name)."""
        self._validate_tenant(tenant_id)
        label = source_table
        if source_table not in {p.source_table_label for p in self._plans}:
            label = {en: lab for lab, en in self._label2en.items()}.get(source_table, source_table)
        plans = [p for p in self._plans if p.source_table_label == label]
        if not plans:
            return EntityRows()

        rows, links = [], []
        for plan in plans:
            conf: dict[str, str] = {}
            fields: dict[str, Any] = {"tenant_id": tenant_id}
            lineage: list[FieldLineageRef] = []
            for rule in plan.rules:
                if rule.transform.startswith("json_collect"):
                    fields[rule.target_field] = self._render_json_collect(rule.source_field, row, conf,
                                                                          rule.target_field)
                    lineage.append(self._lineage(plan, rule))
                    continue
                value = row.get(rule.source_field)
                if rule.transform.startswith("hashkey:"):
                    key_fields = rule.transform.split(":", 1)[1].split("+")
                    fields[rule.target_field] = self._hash(tenant_id, *[row.get(f) for f in key_fields])
                    conf[rule.target_field] = "high"
                elif rule.transform.startswith("codebook:"):
                    fields[rule.target_field] = self._render_codebook(rule.transform, value, conf, rule.target_field,
                                                                      plan.source_table_label)
                else:
                    fields[rule.target_field] = self._render(rule.transform, value, tenant_id, conf,
                                                             rule.target_field)
                lineage.append(self._lineage(plan, rule))
            for key, qualifier in plan.qualifiers.items():
                fields[self._qualifier_columns.get(key, key)] = qualifier
            lineage.extend(self._primary_key_lineage_refs(plan))
            canonical_id = self._canonical_id(plan, tenant_id, row, fields)
            rows.append(CanonicalRow(plan.entity, canonical_id, fields, conf, tuple(lineage)))
            source_pk = self._source_pk(plan, row)
            links.append(SourceRecordLink(
                tenant_id=tenant_id, canonical_table=plan.entity, canonical_id=canonical_id,
                source_table=plan.source_table_en, source_pk=source_pk,
                registry_version=self.registry_version, mapping_version=self.mapping_version,
                row_hash=self._hash(tenant_id, plan.entity, source_pk or ""),
            ))
        return EntityRows(rows=rows, links=links)

    # -- keys -----------------------------------------------------------------------

    def _key_spec(self, entity: str, label: str) -> HashKey | DirectKey | None:
        return self._primary_keys.get((entity, label)) or self._primary_keys.get((entity, None))

    def _pk_field_name(self, entity: str) -> str:
        return self._schema_pk.get(entity, f"{entity}_id")

    def _rule_hashes_pk(self, plan: TransformPlan) -> bool:
        pk_col = self._pk_field_name(plan.entity)
        return any(r.target_field == pk_col and r.transform.startswith(("hash:", "hashkey:")) for r in plan.rules)

    def _primary_key_lineage_refs(self, plan: TransformPlan) -> list[FieldLineageRef]:
        """Lineage for ids derived from ``primary_keys`` rather than a mapping rule."""
        if self._rule_hashes_pk(plan):
            return []
        pk_col = self._pk_field_name(plan.entity)
        spec = self._key_spec(plan.entity, plan.source_table_label)
        common = dict(registry_version=self.registry_version, mapping_version=self.mapping_version,
                      source_system=self._source_system)
        if isinstance(spec, HashKey):
            return [FieldLineageRef(target_field=pk_col, source_table=plan.source_table_en, source_field=source_field,
                                    rule_id=f"{plan.entity}.{pk_col}.primary_key_spec.{index}",
                                    transform="hash:PRIMARY_KEY_SPEC", confidence="high", sensitivity="PSEUDO_ID",
                                    **common)
                    for index, source_field in enumerate(spec.source_fields, start=1)]
        if isinstance(spec, DirectKey):
            return [FieldLineageRef(target_field=pk_col, source_table=plan.source_table_en,
                                    source_field=spec.source_field, rule_id=f"{plan.entity}.{pk_col}.primary_key_spec",
                                    transform="direct:PRIMARY_KEY_SPEC", confidence="high", sensitivity=None,
                                    **common)]
        return []

    def has_primary_key_source_for_plan(self, plan: TransformPlan) -> bool:
        """Whether the plan's entity id comes from a hashing rule or a key spec."""
        return self._rule_hashes_pk(plan) or self._key_spec(plan.entity, plan.source_table_label) is not None

    def _canonical_id(self, plan: TransformPlan, tenant_id: str, row: Mapping[str, Any],
                      fields: Mapping[str, Any]) -> str | None:
        pk_col = self._pk_field_name(plan.entity)
        if pk_col in fields and self._rule_hashes_pk(plan):
            return fields[pk_col]
        spec = self._key_spec(plan.entity, plan.source_table_label)
        if isinstance(spec, HashKey):
            return self._hash(tenant_id, *[row.get(f) for f in spec.source_fields])
        if isinstance(spec, DirectKey):
            value = row.get(spec.source_field)
            return None if value is None else str(value)
        return None

    def _source_pk(self, plan: TransformPlan, row: Mapping[str, Any]) -> Any:
        meta = self._table_meta.get(plan.source_table_label, {})
        keys = meta.get("business_key") or [k for k in meta.get("primary_key", []) if k not in ("rid", "id")]
        return row.get(keys[0]) if keys else None
