"""Zero-dependency, Decimal-exact UCUM clinical lab unit conversion engine.

Designed for clinical data governance pipelines that require:

1. **Exact ``Decimal`` arithmetic** — avoids IEEE-754 binary floating-point
   drift in clinical lab values and conversion factors.
2. **External conversion table injection** — ``unicare-align`` does not hardcode
   host-owned clinical analyte tables (molar masses, IFCC/NGSP affine formulas,
   or institution-specific canonical target units). Callers inject a versioned
   ``LabConversionTable`` whose cryptographic ``table_digest`` is pinned into
   every conversion receipt.
3. **Auditable receipts** — every conversion returns a ``LabUnitConversionReceipt``
   containing original and converted values (exact ``Decimal`` strings), UCUM
   canonical units, conversion method, exact factor/offset, authority metadata,
   ``table_digest``, and ``receipt_digest``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)
from typing import Any, Iterable, Mapping

from .models import canonical_digest
from .ucum import canonicalize_ucum

LAB_UNITS_RULES_VERSION = "lab-units-0.1.0"

_ROUNDING_MODES: dict[str, str] = {
    "ROUND_HALF_UP": ROUND_HALF_UP,
    "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
    "ROUND_UP": ROUND_UP,
    "ROUND_DOWN": ROUND_DOWN,
}

# Exact Decimal scaling factors to base unit per physical dimension.
_DECIMAL_LINEAR_UNITS: dict[str, tuple[str, Decimal]] = {
    # Mass (base: g)
    "kg": ("mass", Decimal("1000")),
    "g": ("mass", Decimal("1")),
    "mg": ("mass", Decimal("0.001")),
    "ug": ("mass", Decimal("0.000001")),
    "ng": ("mass", Decimal("0.000000001")),
    "pg": ("mass", Decimal("0.000000000001")),
    "[lb_av]": ("mass", Decimal("453.59237")),
    "[oz_av]": ("mass", Decimal("28.349523125")),
    # Volume (base: L)
    "L": ("volume", Decimal("1")),
    "dL": ("volume", Decimal("0.1")),
    "mL": ("volume", Decimal("0.001")),
    "uL": ("volume", Decimal("0.000001")),
    "nL": ("volume", Decimal("0.000000001")),
    "[foz_us]": ("volume", Decimal("0.0295735295625")),
    # Length (base: m)
    "m": ("length", Decimal("1")),
    "cm": ("length", Decimal("0.01")),
    "mm": ("length", Decimal("0.001")),
    "[in_i]": ("length", Decimal("0.0254")),
    "[ft_i]": ("length", Decimal("0.3048")),
    # Time (base: s)
    "s": ("time", Decimal("1")),
    "min": ("time", Decimal("60")),
    "h": ("time", Decimal("3600")),
    "d": ("time", Decimal("86400")),
    # Pressure (base: Pa)
    "Pa": ("pressure", Decimal("1")),
    "kPa": ("pressure", Decimal("1000")),
    "mm[Hg]": ("pressure", Decimal("133.322387415")),
    # Substance (base: mol)
    "mol": ("substance", Decimal("1")),
    "mmol": ("substance", Decimal("0.001")),
    "umol": ("substance", Decimal("0.000001")),
    "nmol": ("substance", Decimal("0.000000001")),
    "pmol": ("substance", Decimal("0.000000000001")),
    # Mass concentration (base: g/L)
    "g/L": ("mass_concentration", Decimal("1")),
    "g/dL": ("mass_concentration", Decimal("10")),
    "g/mL": ("mass_concentration", Decimal("1000")),
    "mg/L": ("mass_concentration", Decimal("0.001")),
    "mg/dL": ("mass_concentration", Decimal("0.01")),
    "mg/mL": ("mass_concentration", Decimal("1")),
    "ug/L": ("mass_concentration", Decimal("0.000001")),
    "ug/dL": ("mass_concentration", Decimal("0.00001")),
    "ug/mL": ("mass_concentration", Decimal("0.001")),
    "ng/L": ("mass_concentration", Decimal("0.000000001")),
    "ng/dL": ("mass_concentration", Decimal("0.00000001")),
    "ng/mL": ("mass_concentration", Decimal("0.000001")),
    "pg/mL": ("mass_concentration", Decimal("0.000000001")),
    # Molar concentration (base: mol/L)
    "mol/L": ("molar_concentration", Decimal("1")),
    "mmol/L": ("molar_concentration", Decimal("0.001")),
    "mmol/dL": ("molar_concentration", Decimal("0.01")),
    "umol/L": ("molar_concentration", Decimal("0.000001")),
    "nmol/L": ("molar_concentration", Decimal("0.000000001")),
    "pmol/L": ("molar_concentration", Decimal("0.000000000001")),
    # Catalytic activity concentration (base: U/L)
    "U/L": ("catalytic_activity_concentration", Decimal("1")),
    "U/mL": ("catalytic_activity_concentration", Decimal("1000")),
    "mU/L": ("catalytic_activity_concentration", Decimal("0.001")),
    "mU/mL": ("catalytic_activity_concentration", Decimal("1")),
    "ukat/L": ("catalytic_activity_concentration", Decimal("60")),
    "nkat/L": ("catalytic_activity_concentration", Decimal("0.06")),
}

_TEMPERATURE_UNITS = frozenset({"Cel", "[degF]", "K"})


def _to_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite numeric value, not bool")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        dec = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} must not be empty")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{name} is not a valid decimal: {value!r}") from exc
    else:
        raise ValueError(f"{name} must be Decimal, int, float, or numeric string")
    if not dec.is_finite():
        raise ValueError(f"{name} must be finite")
    return dec


def _format_decimal(value: Decimal) -> str:
    """Stable non-scientific decimal string without negative zero."""
    if value == 0:
        return "0"
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _quantize_decimal(value: Decimal, decimal_places: int | None, rounding_mode: str) -> Decimal:
    if decimal_places is None:
        return value
    if isinstance(decimal_places, bool) or not isinstance(decimal_places, int) or decimal_places < 0:
        raise ValueError("decimal_places must be a non-negative integer")
    if rounding_mode not in _ROUNDING_MODES:
        raise ValueError(f"unsupported rounding_mode: {rounding_mode!r}")
    quantum = Decimal(1).scaleb(-decimal_places)
    return value.quantize(quantum, rounding=_ROUNDING_MODES[rounding_mode])


@dataclass(frozen=True)
class AnalyteConversionRule:
    """Externally injected stoichiometric rule for a single clinical analyte."""

    analyte_code: str
    molar_mass_g_per_mol: Decimal
    canonical_unit: str | None = None
    source_authority: str = "external"
    display_name: str = ""

    def __post_init__(self) -> None:
        if not self.analyte_code or not self.analyte_code.strip():
            raise ValueError("analyte_code must be non-empty")
        molar = _to_decimal(self.molar_mass_g_per_mol, "molar_mass_g_per_mol")
        if molar <= 0:
            raise ValueError("molar_mass_g_per_mol must be positive")
        object.__setattr__(self, "analyte_code", self.analyte_code.strip())
        object.__setattr__(self, "molar_mass_g_per_mol", molar)
        if self.canonical_unit is not None:
            object.__setattr__(self, "canonical_unit", canonicalize_ucum(self.canonical_unit))

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "analyte_code": self.analyte_code,
            "molar_mass_g_per_mol": _format_decimal(self.molar_mass_g_per_mol),
            "source_authority": self.source_authority,
        }
        if self.canonical_unit is not None:
            payload["canonical_unit"] = self.canonical_unit
        if self.display_name:
            payload["display_name"] = self.display_name
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AnalyteConversionRule:
        return cls(
            analyte_code=str(data["analyte_code"]),
            molar_mass_g_per_mol=_to_decimal(data["molar_mass_g_per_mol"], "molar_mass_g_per_mol"),
            canonical_unit=data.get("canonical_unit"),
            source_authority=str(data.get("source_authority", "external")),
            display_name=str(data.get("display_name", "")),
        )


@dataclass(frozen=True)
class CustomUnitRule:
    """Externally injected affine conversion rule: ``target = source * scale + offset``."""

    from_unit: str
    to_unit: str
    scale: Decimal
    offset: Decimal = Decimal("0")
    analyte_code: str | None = None
    source_authority: str = "external"

    def __post_init__(self) -> None:
        src = canonicalize_ucum(self.from_unit)
        dst = canonicalize_ucum(self.to_unit)
        scale = _to_decimal(self.scale, "scale")
        offset = _to_decimal(self.offset, "offset")
        if scale == 0:
            raise ValueError("scale must be non-zero")
        object.__setattr__(self, "from_unit", src)
        object.__setattr__(self, "to_unit", dst)
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "offset", offset)
        if self.analyte_code is not None:
            object.__setattr__(self, "analyte_code", self.analyte_code.strip() or None)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "from_unit": self.from_unit,
            "to_unit": self.to_unit,
            "scale": _format_decimal(self.scale),
            "offset": _format_decimal(self.offset),
            "source_authority": self.source_authority,
        }
        if self.analyte_code is not None:
            payload["analyte_code"] = self.analyte_code
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CustomUnitRule:
        return cls(
            from_unit=str(data["from_unit"]),
            to_unit=str(data["to_unit"]),
            scale=_to_decimal(data["scale"], "scale"),
            offset=_to_decimal(data.get("offset", "0"), "offset"),
            analyte_code=data.get("analyte_code"),
            source_authority=str(data.get("source_authority", "external")),
        )


@dataclass(frozen=True)
class LabConversionTable:
    """Versioned, cryptographically fingerprinted external conversion table."""

    table_id: str
    table_version: str
    analyte_rules: tuple[AnalyteConversionRule, ...] = ()
    custom_rules: tuple[CustomUnitRule, ...] = ()

    def __post_init__(self) -> None:
        if not self.table_id.strip():
            raise ValueError("table_id must be non-empty")
        if not self.table_version.strip():
            raise ValueError("table_version must be non-empty")
        object.__setattr__(
            self,
            "analyte_rules",
            tuple(sorted(self.analyte_rules, key=lambda r: r.analyte_code)),
        )
        object.__setattr__(
            self,
            "custom_rules",
            tuple(
                sorted(
                    self.custom_rules,
                    key=lambda r: (r.analyte_code or "", r.from_unit, r.to_unit),
                )
            ),
        )

    @property
    def table_digest(self) -> str:
        return canonical_digest(self.to_dict())

    def find_analyte(self, analyte_code: str) -> AnalyteConversionRule | None:
        target = analyte_code.strip().lower()
        for rule in self.analyte_rules:
            if rule.analyte_code.lower() == target:
                return rule
        return None

    def find_custom_rule(
        self,
        from_unit: str,
        to_unit: str,
        *,
        analyte_code: str | None = None,
    ) -> tuple[CustomUnitRule, bool] | None:
        """Return ``(rule, is_inverse)`` preferring analyte-scoped rules over generic ones."""
        src = canonicalize_ucum(from_unit)
        dst = canonicalize_ucum(to_unit)
        target_analyte = analyte_code.strip().lower() if analyte_code else None

        candidates: list[tuple[int, CustomUnitRule, bool]] = []
        for rule in self.custom_rules:
            rule_analyte = rule.analyte_code.lower() if rule.analyte_code else None
            if rule_analyte is not None and rule_analyte != target_analyte:
                continue
            priority = 0 if (rule_analyte is not None and rule_analyte == target_analyte) else 1
            if rule.from_unit == src and rule.to_unit == dst:
                candidates.append((priority, rule, False))
            elif rule.from_unit == dst and rule.to_unit == src:
                candidates.append((priority, rule, True))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        _, rule, is_inverse = candidates[0]
        return rule, is_inverse

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "table_version": self.table_version,
            "analyte_rules": sorted(
                (r.to_dict() for r in self.analyte_rules),
                key=lambda d: d["analyte_code"],
            ),
            "custom_rules": sorted(
                (r.to_dict() for r in self.custom_rules),
                key=lambda d: (d.get("analyte_code") or "", d["from_unit"], d["to_unit"]),
            ),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LabConversionTable:
        return cls(
            table_id=str(data["table_id"]),
            table_version=str(data["table_version"]),
            analyte_rules=tuple(
                AnalyteConversionRule.from_dict(item)
                for item in data.get("analyte_rules", ())
            ),
            custom_rules=tuple(
                CustomUnitRule.from_dict(item)
                for item in data.get("custom_rules", ())
            ),
        )


@dataclass(frozen=True)
class LabUnitConversionReceipt:
    """Auditable, precision-preserving receipt for a single lab unit conversion."""

    value: Decimal
    unit: str
    original_value: Decimal
    original_unit: str
    canonical_from_unit: str
    dimension: str
    method: str
    source_authority: str
    factor: Decimal | None = None
    offset: Decimal | None = None
    analyte_code: str | None = None
    used_molar_mass: Decimal | None = None
    table_id: str | None = None
    table_version: str | None = None
    table_digest: str | None = None
    decimal_places: int | None = None
    rounding_mode: str = "ROUND_HALF_UP"
    rules_version: str = LAB_UNITS_RULES_VERSION
    receipt_digest: str = ""

    def __post_init__(self) -> None:
        if not self.receipt_digest:
            body = self._body_dict()
            object.__setattr__(self, "receipt_digest", canonical_digest(body))

    def _body_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "value": format(self.value, "f") if self.decimal_places is not None else _format_decimal(self.value),
            "unit": self.unit,
            "original_value": _format_decimal(self.original_value),
            "original_unit": self.original_unit,
            "canonical_from_unit": self.canonical_from_unit,
            "dimension": self.dimension,
            "method": self.method,
            "source_authority": self.source_authority,
            "rounding_mode": self.rounding_mode,
            "rules_version": self.rules_version,
        }
        if self.factor is not None:
            payload["factor"] = _format_decimal(self.factor)
        if self.offset is not None:
            payload["offset"] = _format_decimal(self.offset)
        if self.analyte_code is not None:
            payload["analyte_code"] = self.analyte_code
        if self.used_molar_mass is not None:
            payload["used_molar_mass"] = _format_decimal(self.used_molar_mass)
        if self.table_id is not None:
            payload["table_id"] = self.table_id
        if self.table_version is not None:
            payload["table_version"] = self.table_version
        if self.table_digest is not None:
            payload["table_digest"] = self.table_digest
        if self.decimal_places is not None:
            payload["decimal_places"] = self.decimal_places
        return payload

    def to_dict(self) -> dict[str, Any]:
        payload = self._body_dict()
        payload["receipt_digest"] = self.receipt_digest
        return payload


@dataclass(frozen=True)
class LabUnitBatchResult:
    """Result of converting a batch of clinical lab records."""

    records: tuple[dict[str, Any], ...]
    receipts: tuple[LabUnitConversionReceipt, ...]
    converted_count: int
    skipped_count: int
    errors: tuple[dict[str, Any], ...]
    table_id: str | None
    table_version: str | None
    table_digest: str | None
    batch_digest: str
    rules_version: str = LAB_UNITS_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "converted_count": self.converted_count,
            "skipped_count": self.skipped_count,
            "errors": list(self.errors),
            "table_id": self.table_id,
            "table_version": self.table_version,
            "table_digest": self.table_digest,
            "batch_digest": self.batch_digest,
            "rules_version": self.rules_version,
            "receipts": [r.to_dict() for r in self.receipts],
        }


def _convert_temp_decimal(value: Decimal, src: str, dst: str) -> Decimal:
    if src == dst:
        return value
    if src == "Cel":
        c = value
    elif src == "[degF]":
        c = (value - Decimal("32")) * Decimal("5") / Decimal("9")
    elif src == "K":
        c = value - Decimal("273.15")
    else:  # pragma: no cover
        raise ValueError(f"unsupported temperature unit: {src}")
    if dst == "Cel":
        return c
    if dst == "[degF]":
        return c * Decimal("9") / Decimal("5") + Decimal("32")
    if dst == "K":
        return c + Decimal("273.15")
    raise ValueError(f"unsupported temperature unit: {dst}")  # pragma: no cover


class LabUnitConverter:
    """Decimal-exact UCUM lab unit converter with external table injection."""

    def __init__(
        self,
        table: LabConversionTable | None = None,
        *,
        default_rounding_mode: str = "ROUND_HALF_UP",
    ) -> None:
        if default_rounding_mode not in _ROUNDING_MODES:
            raise ValueError(f"unsupported rounding_mode: {default_rounding_mode!r}")
        self.table = table
        self.default_rounding_mode = default_rounding_mode

    def convert(
        self,
        value: Decimal | int | float | str,
        from_unit: str,
        to_unit: str,
        *,
        analyte_code: str | None = None,
        molar_mass_g_per_mol: Decimal | int | float | str | None = None,
        decimal_places: int | None = None,
        rounding_mode: str | None = None,
    ) -> LabUnitConversionReceipt:
        orig_dec = _to_decimal(value, "value")
        mode = rounding_mode or self.default_rounding_mode
        if mode not in _ROUNDING_MODES:
            raise ValueError(f"unsupported rounding_mode: {mode!r}")

        src = canonicalize_ucum(from_unit)
        dst = canonicalize_ucum(to_unit)

        table_id = self.table.table_id if self.table else None
        table_version = self.table.table_version if self.table else None
        table_digest = self.table.table_digest if self.table else None

        # 1. Exact identity conversion
        if src == dst:
            dim = "temperature" if src in _TEMPERATURE_UNITS else (
                _DECIMAL_LINEAR_UNITS[src][0] if src in _DECIMAL_LINEAR_UNITS else "custom"
            )
            out_val = _quantize_decimal(orig_dec, decimal_places, mode)
            return LabUnitConversionReceipt(
                value=out_val,
                unit=dst,
                original_value=orig_dec,
                original_unit=from_unit,
                canonical_from_unit=src,
                dimension=dim,
                method="identity",
                source_authority="ucum-si-exact",
                factor=Decimal("1"),
                analyte_code=analyte_code,
                table_id=table_id,
                table_version=table_version,
                table_digest=table_digest,
                decimal_places=decimal_places,
                rounding_mode=mode,
            )

        # 2. Externally injected custom affine rule (takes precedence for analyte-specific standards)
        if self.table is not None:
            custom_match = self.table.find_custom_rule(src, dst, analyte_code=analyte_code)
            if custom_match is not None:
                rule, is_inverse = custom_match
                if not is_inverse:
                    raw_out = orig_dec * rule.scale + rule.offset
                    factor: Decimal | None = rule.scale
                    offset: Decimal | None = rule.offset
                    method = "custom_rule_forward"
                else:
                    raw_out = (orig_dec - rule.offset) / rule.scale
                    factor = Decimal("1") / rule.scale
                    offset = -rule.offset / rule.scale
                    method = "custom_rule_inverse"
                out_val = _quantize_decimal(raw_out, decimal_places, mode)
                return LabUnitConversionReceipt(
                    value=out_val,
                    unit=dst,
                    original_value=orig_dec,
                    original_unit=from_unit,
                    canonical_from_unit=src,
                    dimension="custom_affine",
                    method=method,
                    source_authority=rule.source_authority,
                    factor=factor,
                    offset=offset,
                    analyte_code=analyte_code or rule.analyte_code,
                    table_id=table_id,
                    table_version=table_version,
                    table_digest=table_digest,
                    decimal_places=decimal_places,
                    rounding_mode=mode,
                )

        # 3. Temperature affine conversion
        if src in _TEMPERATURE_UNITS and dst in _TEMPERATURE_UNITS:
            raw_out = _convert_temp_decimal(orig_dec, src, dst)
            out_val = _quantize_decimal(raw_out, decimal_places, mode)
            return LabUnitConversionReceipt(
                value=out_val,
                unit=dst,
                original_value=orig_dec,
                original_unit=from_unit,
                canonical_from_unit=src,
                dimension="temperature",
                method="temperature_affine",
                source_authority="ucum-si-exact",
                analyte_code=analyte_code,
                table_id=table_id,
                table_version=table_version,
                table_digest=table_digest,
                decimal_places=decimal_places,
                rounding_mode=mode,
            )

        # 4. Linear dimensional & stoichiometric conversions
        src_entry = _DECIMAL_LINEAR_UNITS.get(src)
        dst_entry = _DECIMAL_LINEAR_UNITS.get(dst)
        if src_entry is None:
            raise ValueError(f"unsupported UCUM source unit: {from_unit!r}")
        if dst_entry is None:
            raise ValueError(f"unsupported UCUM target unit: {to_unit!r}")

        src_dim, src_scale = src_entry
        dst_dim, dst_scale = dst_entry

        if src_dim == dst_dim:
            factor = src_scale / dst_scale
            raw_out = orig_dec * factor
            out_val = _quantize_decimal(raw_out, decimal_places, mode)
            return LabUnitConversionReceipt(
                value=out_val,
                unit=dst,
                original_value=orig_dec,
                original_unit=from_unit,
                canonical_from_unit=src,
                dimension=src_dim,
                method="dimensional_linear",
                source_authority="ucum-si-exact",
                factor=factor,
                analyte_code=analyte_code,
                table_id=table_id,
                table_version=table_version,
                table_digest=table_digest,
                decimal_places=decimal_places,
                rounding_mode=mode,
            )

        if {src_dim, dst_dim} == {"mass_concentration", "molar_concentration"}:
            authority = "caller-supplied"
            molar_dec: Decimal | None = None
            if molar_mass_g_per_mol is not None:
                molar_dec = _to_decimal(molar_mass_g_per_mol, "molar_mass_g_per_mol")
                if molar_dec <= 0:
                    raise ValueError("molar_mass_g_per_mol must be positive")
            elif self.table is not None and analyte_code:
                analyte_rule = self.table.find_analyte(analyte_code)
                if analyte_rule is not None:
                    molar_dec = analyte_rule.molar_mass_g_per_mol
                    authority = analyte_rule.source_authority
            if molar_dec is None:
                raise ValueError(
                    f"converting between {src_dim} ({src}) and {dst_dim} ({dst}) "
                    "requires molar_mass_g_per_mol or an injected LabConversionTable rule"
                )
            if src_dim == "mass_concentration":
                factor = src_scale / (molar_dec * dst_scale)
            else:
                factor = (src_scale * molar_dec) / dst_scale
            raw_out = orig_dec * factor
            out_val = _quantize_decimal(raw_out, decimal_places, mode)
            return LabUnitConversionReceipt(
                value=out_val,
                unit=dst,
                original_value=orig_dec,
                original_unit=from_unit,
                canonical_from_unit=src,
                dimension=f"{src_dim}->{dst_dim}",
                method="stoichiometric_molar_mass",
                source_authority=authority,
                factor=factor,
                analyte_code=analyte_code,
                used_molar_mass=molar_dec,
                table_id=table_id,
                table_version=table_version,
                table_digest=table_digest,
                decimal_places=decimal_places,
                rounding_mode=mode,
            )

        raise ValueError(
            f"incompatible UCUM dimensions: {from_unit!r} ({src_dim}) -> {to_unit!r} ({dst_dim})"
        )

    def convert_record(
        self,
        record: Mapping[str, Any],
        *,
        target_unit: str | None = None,
        analyte_field: str = "analyte_code",
        value_field: str = "value",
        unit_field: str = "unit",
        decimal_places: int | None = None,
        rounding_mode: str | None = None,
        attach_receipt: bool = True,
        value_as_string: bool = True,
    ) -> tuple[dict[str, Any], LabUnitConversionReceipt | None]:
        """Convert a single lab record non-destructively and return ``(record, receipt)``."""
        out = dict(record)
        if value_field not in record or unit_field not in record:
            return out, None
        raw_value = record[value_field]
        raw_unit = record[unit_field]
        if raw_value is None or raw_unit is None or str(raw_unit).strip() == "":
            return out, None

        analyte_raw = record.get(analyte_field)
        analyte_code = str(analyte_raw).strip() if analyte_raw is not None and str(analyte_raw).strip() else None

        resolved_target = target_unit
        if resolved_target is None and self.table is not None and analyte_code:
            rule = self.table.find_analyte(analyte_code)
            if rule is not None:
                resolved_target = rule.canonical_unit
        if resolved_target is None:
            return out, None

        receipt = self.convert(
            raw_value,
            str(raw_unit),
            resolved_target,
            analyte_code=analyte_code,
            decimal_places=decimal_places,
            rounding_mode=rounding_mode,
        )
        out[value_field] = (
            receipt.to_dict()["value"] if value_as_string else receipt.value
        )
        out[unit_field] = receipt.unit
        if attach_receipt:
            out["unit_conversion_receipt"] = receipt.to_dict()
        return out, receipt

    def convert_batch(
        self,
        records: Iterable[Mapping[str, Any]],
        *,
        target_unit: str | None = None,
        analyte_field: str = "analyte_code",
        value_field: str = "value",
        unit_field: str = "unit",
        decimal_places: int | None = None,
        rounding_mode: str | None = None,
        attach_receipt: bool = True,
        value_as_string: bool = True,
        strict: bool = False,
    ) -> LabUnitBatchResult:
        """Convert a batch of clinical lab records with aggregated audit receipts."""
        out_records: list[dict[str, Any]] = []
        receipts: list[LabUnitConversionReceipt] = []
        errors: list[dict[str, Any]] = []
        converted_count = 0
        skipped_count = 0

        for idx, rec in enumerate(records):
            try:
                converted_rec, receipt = self.convert_record(
                    rec,
                    target_unit=target_unit,
                    analyte_field=analyte_field,
                    value_field=value_field,
                    unit_field=unit_field,
                    decimal_places=decimal_places,
                    rounding_mode=rounding_mode,
                    attach_receipt=attach_receipt,
                    value_as_string=value_as_string,
                )
            except ValueError as exc:
                if strict:
                    raise
                out_records.append(dict(rec))
                errors.append({"index": idx, "error": str(exc)})
                continue
            out_records.append(converted_rec)
            if receipt is not None:
                receipts.append(receipt)
                converted_count += 1
            else:
                skipped_count += 1

        table_id = self.table.table_id if self.table else None
        table_version = self.table.table_version if self.table else None
        table_digest = self.table.table_digest if self.table else None
        batch_digest = canonical_digest({
            "rules_version": LAB_UNITS_RULES_VERSION,
            "table_digest": table_digest,
            "receipt_digests": [r.receipt_digest for r in receipts],
            "errors": errors,
        })
        return LabUnitBatchResult(
            records=tuple(out_records),
            receipts=tuple(receipts),
            converted_count=converted_count,
            skipped_count=skipped_count,
            errors=tuple(errors),
            table_id=table_id,
            table_version=table_version,
            table_digest=table_digest,
            batch_digest=batch_digest,
        )


def convert_lab_unit(
    value: Decimal | int | float | str,
    from_unit: str,
    to_unit: str,
    *,
    table: LabConversionTable | None = None,
    analyte_code: str | None = None,
    molar_mass_g_per_mol: Decimal | int | float | str | None = None,
    decimal_places: int | None = None,
    rounding_mode: str = "ROUND_HALF_UP",
) -> LabUnitConversionReceipt:
    """Convenience single-call wrapper around ``LabUnitConverter``."""
    return LabUnitConverter(table=table, default_rounding_mode=rounding_mode).convert(
        value,
        from_unit,
        to_unit,
        analyte_code=analyte_code,
        molar_mass_g_per_mol=molar_mass_g_per_mol,
        decimal_places=decimal_places,
        rounding_mode=rounding_mode,
    )


__all__ = [
    "AnalyteConversionRule",
    "CustomUnitRule",
    "LAB_UNITS_RULES_VERSION",
    "LabConversionTable",
    "LabUnitBatchResult",
    "LabUnitConversionReceipt",
    "LabUnitConverter",
    "convert_lab_unit",
]
