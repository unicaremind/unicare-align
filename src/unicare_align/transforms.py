"""Rule-driven record transformation (source path -> typed target field).

Profile ``unicareos-transform-v1`` reproduces the field mapping of the UniCareOS
SDK ``TransformOperator.transform`` before its Arrow conversion: nested source
paths, required fields with defaults, named transform functions and type
conversion, including the original quirks (``bool`` uses Python truthiness, so
``"false"`` becomes ``True``; text transforms map falsy input to ``None``). See
docs/TRANSFORMS.md.

Left to the host: Arrow/Polars conversion, the logic stamp (it carries a wall
clock and a hospital id), patient-id injection and logging. Batches report every
rejected record instead of logging and dropping it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from .standardization import normalize_boolean

TRANSFORM_PROFILES = ("unicareos-transform-v1", "transform-v2")
TRANSFORM_RULES_VERSION = {
    "unicareos-transform-v1": "transform-legacy-0.1.0",
    "transform-v2": "transform-0.2.0",
}

_TIMESTAMP_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S")


def parse_timestamp(value: Any) -> datetime | None:
    """A datetime as is; a string in one of four formats; anything else ``None``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in _TIMESTAMP_FORMATS:
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


def _strict_bool(value: Any) -> bool:
    parsed = normalize_boolean(value)
    if parsed is None:
        raise ValueError(f"cannot parse boolean value: {value!r}")
    return parsed


def _strict_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("bool is not a valid integer")
    return int(value)


def _strict_float(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("bool is not a valid float")
    return float(value)


BUILTIN_TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "uppercase": lambda x: str(x).upper() if x else None,
    "lowercase": lambda x: str(x).lower() if x else None,
    "trim": lambda x: str(x).strip() if x else None,
    "to_int": lambda x: int(x) if x is not None else None,
    "to_float": lambda x: float(x) if x is not None else None,
    "to_timestamp": parse_timestamp,
}

STRICT_BUILTIN_TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "uppercase": lambda x: str(x).upper() if x is not None else None,
    "lowercase": lambda x: str(x).lower() if x is not None else None,
    "trim": lambda x: str(x).strip() if x is not None else None,
    "to_int": lambda x: _strict_int(x) if x is not None else None,
    "to_float": lambda x: _strict_float(x) if x is not None else None,
    "to_timestamp": parse_timestamp,
}

FIELD_TYPES: dict[str, Callable[[Any], Any]] = {
    "string": str,
    "int64": int,
    "int32": int,
    "float64": float,
    "float32": float,
    "bool": bool,
    "timestamp": parse_timestamp,
}

STRICT_FIELD_TYPES: dict[str, Callable[[Any], Any]] = {
    "string": str,
    "int64": _strict_int,
    "int32": _strict_int,
    "float64": _strict_float,
    "float32": _strict_float,
    "bool": _strict_bool,
    "timestamp": parse_timestamp,
}


@dataclass(frozen=True)
class TransformRule:
    source_field: str
    target_field: str
    field_type: str
    required: bool = True
    default_value: Any = None
    transform_func: str | None = None

    def __post_init__(self) -> None:
        if not self.source_field or not self.target_field:
            raise ValueError("source_field and target_field are required")
        if self.field_type not in FIELD_TYPES:
            raise ValueError(f"Unsupported type: {self.field_type}")


@dataclass(frozen=True)
class TransformRejection:
    index: int
    error: str


@dataclass(frozen=True)
class TransformBatchResult:
    records: tuple[dict[str, Any], ...]
    rejected: tuple[TransformRejection, ...]
    rules_version: str


def get_path(data: Any, path: str) -> Any:
    """Value at a dotted path such as ``patient.info.name``; ``None`` when absent."""
    value = data
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
        if value is None:
            return None
    return value


def _validate_profile(profile: str) -> None:
    if profile not in TRANSFORM_PROFILES:
        raise ValueError("unsupported transform profile")


def apply_transform_rules(
    record: Mapping[str, Any], rules: Sequence[TransformRule],
    *, transforms: Mapping[str, Callable[[Any], Any]] | None = None,
    profile: str = "unicareos-transform-v1",
) -> dict[str, Any]:
    """Build one target record from ``rules``, in rule order.

    A missing required field without a default raises ``ValueError``. ``transforms``
    adds or overrides named transform functions; an unknown name raises.
    """
    _validate_profile(profile)
    is_v2 = profile == "transform-v2"
    builtins = STRICT_BUILTIN_TRANSFORMS if is_v2 else BUILTIN_TRANSFORMS
    field_types = STRICT_FIELD_TYPES if is_v2 else FIELD_TYPES
    custom = transforms or {}
    out: dict[str, Any] = {}
    for rule in rules:
        value = get_path(record, rule.source_field)
        if value is None:
            if rule.required and rule.default_value is None:
                raise ValueError(f"Required field missing: {rule.source_field} -> {rule.target_field}")
            value = rule.default_value
        if rule.transform_func:
            func = custom.get(rule.transform_func) or builtins.get(rule.transform_func)
            if func is None:
                raise ValueError(f"Transform function not found: {rule.transform_func}")
            value = func(value)
        if value is not None:
            try:
                value = field_types[rule.field_type](value)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Failed to convert {value} to {rule.field_type}: {exc}") from exc
        out[rule.target_field] = value
    return out


def apply_transform_rules_batch(
    records: Sequence[Mapping[str, Any]], rules: Sequence[TransformRule],
    *, transforms: Mapping[str, Callable[[Any], Any]] | None = None,
    profile: str = "unicareos-transform-v1",
) -> TransformBatchResult:
    """Transform every record. A record failing with ValueError or TypeError is
    reported with its index and error, never dropped silently."""
    _validate_profile(profile)
    done: list[dict[str, Any]] = []
    rejected: list[TransformRejection] = []
    for index, record in enumerate(records):
        try:
            done.append(apply_transform_rules(record, rules, transforms=transforms, profile=profile))
        except (ValueError, TypeError) as exc:  # data errors; programming errors propagate
            rejected.append(TransformRejection(index=index, error=f"{type(exc).__name__}: {exc}"))
    return TransformBatchResult(tuple(done), tuple(rejected), TRANSFORM_RULES_VERSION[profile])
