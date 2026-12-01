"""Eight-stage record cleaning and record-level quality, extracted from UniCareOS.

Profile ``unicareos-cleaning-v1`` reproduces the UniCareOS promotion pipeline's
``cleaning_handler`` (run_cleaning, evaluate_quality, apply_field_mapping) output
for output, including its quirks, so a host can shadow-compare and cut over
without a behaviour change. Known quirks are listed in docs/CLEANING.md; they are
fixed only in a later, explicitly selected profile.

Host responsibilities stay out: metrics, latency measurement, zone promotion,
tenant binding, persistence. Time is an input (``now_epoch``), never read here,
so the same inputs always give the same result.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any, Callable, Mapping

from .models import canonical_digest
from .standardization import normalize_boolean

CLEANING_PROFILES = ("unicareos-cleaning-v1", "cleaning-v2")
CLEANING_RULES_VERSION = {
    "unicareos-cleaning-v1": "cleaning-legacy-0.1.0",
    "cleaning-v2": "cleaning-0.2.0",
}

CLEANING_STAGES = (
    "schema_validation",
    "type_coercion",
    "null_handling",
    "deduplication",
    "normalization",
    "enrichment",
    "semantic_validation",
    "quality_scoring",
)

def _strict_bool(v: Any) -> bool:
    parsed = normalize_boolean(v)
    if parsed is None:
        raise ValueError(f"cannot coerce {v!r} to bool")
    return parsed


def _strict_int(v: Any) -> int:
    if isinstance(v, bool):
        raise ValueError("bool is not int")
    return int(v)


def _strict_float(v: Any) -> float:
    if isinstance(v, bool):
        raise ValueError("bool is not float")
    return float(v)


_TYPE_COERCIONS: dict[str, Callable[[Any], Any]] = {
    "int": lambda v: int(v),
    "float": lambda v: float(v),
    "bool": lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "1", "yes"),
    "str": lambda v: str(v),
}

_STRICT_TYPE_COERCIONS: dict[str, Callable[[Any], Any]] = {
    "int": _strict_int,
    "float": _strict_float,
    "bool": _strict_bool,
    "str": lambda v: str(v),
}


@dataclass(frozen=True)
class CleaningResult:
    passed: bool
    cleaned_data: dict[str, Any]
    quality_score: float
    stages_completed: tuple[str, ...]
    warnings: tuple[str, ...]
    rules_version: str


def _validate_profile(profile: str) -> None:
    if profile not in CLEANING_PROFILES:
        raise ValueError("unsupported cleaning profile")


def _schema_validation(data: dict, ctx: Mapping, warnings: list[str]) -> dict:
    if not data:
        warnings.append("schema_validation: empty data")
    schema = ctx.get("schema")
    if schema:
        for key in schema:
            if key not in data:
                warnings.append(f"schema_validation: missing field '{key}'")
    return data


def _type_coercion(data: dict, ctx: Mapping, warnings: list[str], *, strict: bool = False) -> dict:
    schema = ctx.get("schema", {})
    coercions = _STRICT_TYPE_COERCIONS if strict else _TYPE_COERCIONS
    result = dict(data)
    for key, target_type in schema.items():
        if key in result and target_type in coercions:
            try:
                result[key] = coercions[target_type](result[key])
            except (ValueError, TypeError):
                warnings.append(f"type_coercion: cannot convert '{key}' to {target_type}")
    return result


def _null_handling(data: dict, ctx: Mapping, warnings: list[str]) -> dict:
    result = dict(data)
    defaults = ctx.get("null_defaults", {})
    for key, value in result.items():
        if value is None:
            if key in defaults:
                result[key] = defaults[key]
            else:
                warnings.append(f"null_handling: field '{key}' is null")
    return result


def _deduplication(data: dict, ctx: Mapping, warnings: list[str], *, canonical: bool = False) -> dict:
    records = data.get("records") if isinstance(data.get("records"), list) else None
    if records is None:
        return data
    dedup_keys = ctx.get("dedup_keys", [])
    seen: set[str] = set()
    unique = []
    for record in records:
        if canonical:
            key_obj = {k: record.get(k) for k in dedup_keys} if dedup_keys else record
            signature = canonical_digest(key_obj)
        else:
            # Compatibility signature: Python repr of the sorted items (legacy). It is
            # deterministic for one Python version but is not a cross-language contract.
            if dedup_keys:
                payload = "|".join(str(record.get(k, "")) for k in dedup_keys)
            else:
                payload = str(sorted(record.items()))
            signature = hashlib.sha256(payload.encode()).hexdigest()
        if signature not in seen:
            seen.add(signature)
            unique.append(record)
        else:
            warnings.append(f"deduplication: removed duplicate record (sig={signature[:8]})")
    result = dict(data)
    result["records"] = unique
    return result


def _normalization(data: dict, ctx: Mapping, warnings: list[str]) -> dict:
    result = dict(data)
    for key, value in result.items():
        if isinstance(value, str):
            result[key] = value.strip()
    return result


def _enrichment(data: dict, ctx: Mapping, warnings: list[str]) -> dict:
    """Enrichment never overwrites a source value: it writes ``_enriched_<key>``."""
    result = dict(data)
    for key, value in ctx.get("enrichments", {}).items():
        result[f"_enriched_{key}"] = value
    return result


def _semantic_validation(data: dict, ctx: Mapping, warnings: list[str]) -> dict:
    for key, rule in ctx.get("semantic_rules", {}).items():
        value = data.get(key)
        if value is not None and isinstance(rule, str):
            if not re.match(rule, str(value)):
                warnings.append(f"semantic_validation: '{key}' failed pattern '{rule}'")
    return data


def _quality_score(data: Mapping) -> float:
    values = [v for v in data.values() if not isinstance(v, (list, dict))]
    total = max(len(values), 1)
    return sum(1 for v in values if v is not None) / total


_STAGES: dict[str, Callable[[dict, Mapping, list[str]], dict]] = {
    "schema_validation": _schema_validation,
    "type_coercion": _type_coercion,
    "null_handling": _null_handling,
    "deduplication": _deduplication,
    "normalization": _normalization,
    "enrichment": _enrichment,
    "semantic_validation": _semantic_validation,
}


def clean_record(
    data: Mapping[str, Any], config: Mapping[str, Any] | None = None,
    *, profile: str = "unicareos-cleaning-v1",
) -> CleaningResult:
    """Run the eight cleaning stages in order and score the result.

    ``config`` keys: ``schema`` (field -> int|float|bool|str), ``null_defaults``,
    ``dedup_keys`` (applied to a ``records`` list), ``enrichments``,
    ``semantic_rules`` (field -> regex). The record passes when at least half of
    its scalar fields are non-null.
    """
    _validate_profile(profile)
    ctx = config or {}
    cleaned = dict(data)
    warnings: list[str] = []
    completed: list[str] = []
    score = 0.0
    is_v2 = profile == "cleaning-v2"
    for stage in CLEANING_STAGES:
        if stage == "quality_scoring":
            score = _quality_score(cleaned)
        elif stage == "type_coercion":
            cleaned = _type_coercion(cleaned, ctx, warnings, strict=is_v2)
        elif stage == "deduplication":
            cleaned = _deduplication(cleaned, ctx, warnings, canonical=is_v2)
        else:
            cleaned = _STAGES[stage](cleaned, ctx, warnings)
        completed.append(stage)
    return CleaningResult(
        passed=score >= 0.5,
        cleaned_data=cleaned,
        quality_score=score,
        stages_completed=tuple(completed),
        warnings=tuple(warnings),
        rules_version=CLEANING_RULES_VERSION[profile],
    )


def evaluate_record_quality(
    data: Mapping[str, Any], config: Mapping[str, Any] | None = None,
    *, now_epoch: float | None = None, profile: str = "unicareos-cleaning-v1",
) -> dict[str, float]:
    """Five-dimension record quality: completeness, uniqueness, range, pattern, freshness.

    ``config`` keys: ``range_rules`` (field -> (low, high)), ``pattern_rules``
    (field -> regex), ``freshness_threshold_seconds`` and ``last_modified_epoch``.
    Freshness needs ``now_epoch`` from the caller; a missing ``last_modified_epoch``
    counts as modified now. ``overall`` is the mean of the five dimensions.
    """
    _validate_profile(profile)
    ctx = config or {}
    flat = [v for v in data.values() if not isinstance(v, (list, dict))]
    total = max(len(flat), 1)
    completeness = sum(1 for v in flat if v is not None) / total
    non_null_strings = [str(v) for v in flat if v is not None]
    uniqueness = len(set(non_null_strings)) / total if non_null_strings else 0.0

    range_rules = ctx.get("range_rules", {})
    if range_rules:
        in_range = checked = 0
        for key, (low, high) in range_rules.items():
            value = data.get(key)
            if value is not None:
                checked += 1
                try:
                    if low <= float(value) <= high:
                        in_range += 1
                except (ValueError, TypeError):
                    pass
        range_score = in_range / max(checked, 1)
    else:
        range_score = 1.0

    pattern_rules = ctx.get("pattern_rules", {})
    if pattern_rules:
        matched = checked = 0
        for key, pattern in pattern_rules.items():
            value = data.get(key)
            if value is not None:
                checked += 1
                if re.match(pattern, str(value)):
                    matched += 1
        pattern_score = matched / max(checked, 1)
    else:
        pattern_score = 1.0

    threshold = ctx.get("freshness_threshold_seconds")
    if threshold is not None:
        if now_epoch is None:
            raise ValueError("now_epoch is required when freshness_threshold_seconds is set")
        elapsed = now_epoch - ctx.get("last_modified_epoch", now_epoch)
        freshness = max(0.0, min(1.0, 1.0 - elapsed / threshold))
    else:
        freshness = 1.0

    dims = {
        "completeness": completeness,
        "uniqueness": uniqueness,
        "range": range_score,
        "pattern": pattern_score,
        "freshness": freshness,
    }
    dims["overall"] = sum(dims.values()) / len(dims)
    return dims


def apply_field_mappings(data: Mapping[str, Any], mappings: Any) -> dict[str, Any]:
    """Copy ``source_field`` to ``target_field`` for each mapping whose
    ``decision_status`` is ``ACTIVE``. ``mappings`` is a list, or a mapping
    holding it under ``"mappings"``. Source fields are kept."""
    items = mappings if isinstance(mappings, list) else (mappings or {}).get("mappings", [])
    result = dict(data)
    for mapping in items:
        if mapping.get("decision_status") != "ACTIVE":
            continue
        source = mapping.get("source_field")
        if source in data:
            result[mapping.get("target_field")] = data[source]
    return result
