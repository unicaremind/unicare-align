"""Dependency-free schema/profile validation for JSON-like records."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping

from .models import canonical_digest


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str = "any"
    required: bool = False
    enum: tuple[Any, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    pattern: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("field name is required")
        if self.type not in {"any", "string", "number", "integer", "boolean", "object", "array"}:
            raise ValueError(f"unsupported field type: {self.type}")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum must not exceed maximum")
        if self.pattern is not None:
            re.compile(self.pattern)


@dataclass(frozen=True)
class RecordRejection:
    index: int
    record: Any
    errors: tuple[str, ...]


@dataclass(frozen=True)
class ValidationReport:
    valid_records: tuple[Mapping[str, Any], ...]
    rejected_records: tuple[RecordRejection, ...]
    profile_digest: str

    @property
    def status(self) -> str:
        return "PASS" if not self.rejected_records else "PARTIAL"


def _type_matches(value: Any, expected: str) -> bool:
    return {
        "any": True,
        "string": isinstance(value, str),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "object": isinstance(value, Mapping),
        "array": isinstance(value, list),
    }.get(expected, False)


def validate_records(
    records: Iterable[Mapping[str, Any]],
    fields: Iterable[FieldSpec],
) -> ValidationReport:
    """Validate records and retain rejected input for host review/routing."""
    specs = tuple(fields)
    profile_digest = canonical_digest([
        {
            "name": spec.name, "type": spec.type, "required": spec.required,
            "enum": list(spec.enum), "minimum": spec.minimum,
            "maximum": spec.maximum, "pattern": spec.pattern,
        }
        for spec in specs
    ])
    valid: list[Mapping[str, Any]] = []
    rejected: list[RecordRejection] = []
    for index, record in enumerate(records):
        errors: list[str] = []
        if not isinstance(record, Mapping):
            rejected.append(RecordRejection(index, record, ("record must be an object",)))
            continue
        for spec in specs:
            value = record.get(spec.name)
            if spec.required and (spec.name not in record or value is None):
                errors.append(f"{spec.name}:required")
                continue
            if value is None:
                continue
            if spec.type != "any" and not _type_matches(value, spec.type):
                errors.append(f"{spec.name}:type:{spec.type}")
                continue
            if spec.enum and value not in spec.enum:
                errors.append(f"{spec.name}:enum")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if spec.minimum is not None and value < spec.minimum:
                    errors.append(f"{spec.name}:minimum")
                if spec.maximum is not None and value > spec.maximum:
                    errors.append(f"{spec.name}:maximum")
            if spec.pattern and isinstance(value, str) and not re.fullmatch(spec.pattern, value):
                errors.append(f"{spec.name}:pattern")
        if errors:
            rejected.append(RecordRejection(index, record, tuple(errors)))
        else:
            valid.append(record)
    return ValidationReport(tuple(valid), tuple(rejected), profile_digest)
