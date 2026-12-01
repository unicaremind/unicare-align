"""Deterministic, zero-dependency UCUM physical & clinical lab unit conversion.

This module provides pure dimensional conversions and UCUM code canonicalization
without embedding host-owned clinical terminology or analyte authority tables:

* Pure physical/dimensional conversions (mass, volume, length, time, temperature,
  pressure, substance, mass concentration, molar concentration, catalytic
  activity concentration) require no clinical tables.
* Cross-dimension mass <-> molar concentration conversions (e.g. ``mg/dL`` <->
  ``mmol/L`` or ``umol/L``) use pure stoichiometry (``g/L = mol/L * M``) with
  an explicit caller-supplied ``molar_mass_g_per_mol`` so clinical analyte
  authority stays with the host terminology service.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping

UCUM_RULES_VERSION = "ucum-0.1.0"

# Canonical UCUM code -> (dimension, factor_to_base_unit)
# Base units:
#   mass: g
#   volume: L
#   length: m
#   time: s
#   pressure: Pa
#   substance: mol
#   mass_concentration: g/L
#   molar_concentration: mol/L
#   catalytic_activity_concentration: U/L
_LINEAR_UNITS: dict[str, tuple[str, float]] = {
    # Mass (base: g)
    "kg": ("mass", 1e3),
    "g": ("mass", 1.0),
    "mg": ("mass", 1e-3),
    "ug": ("mass", 1e-6),
    "ng": ("mass", 1e-9),
    "pg": ("mass", 1e-12),
    "[lb_av]": ("mass", 453.59237),
    "[oz_av]": ("mass", 28.349523125),
    # Volume (base: L)
    "L": ("volume", 1.0),
    "dL": ("volume", 1e-1),
    "mL": ("volume", 1e-3),
    "uL": ("volume", 1e-6),
    "nL": ("volume", 1e-9),
    "[foz_us]": ("volume", 0.0295735295625),
    # Length (base: m)
    "m": ("length", 1.0),
    "cm": ("length", 1e-2),
    "mm": ("length", 1e-3),
    "[in_i]": ("length", 0.0254),
    "[ft_i]": ("length", 0.3048),
    # Time (base: s)
    "s": ("time", 1.0),
    "min": ("time", 60.0),
    "h": ("time", 3600.0),
    "d": ("time", 86400.0),
    # Pressure (base: Pa)
    "Pa": ("pressure", 1.0),
    "kPa": ("pressure", 1e3),
    "mm[Hg]": ("pressure", 133.322387415),
    # Substance (base: mol)
    "mol": ("substance", 1.0),
    "mmol": ("substance", 1e-3),
    "umol": ("substance", 1e-6),
    "nmol": ("substance", 1e-9),
    "pmol": ("substance", 1e-12),
    # Mass concentration (base: g/L)
    "g/L": ("mass_concentration", 1.0),
    "g/dL": ("mass_concentration", 10.0),
    "g/mL": ("mass_concentration", 1e3),
    "mg/L": ("mass_concentration", 1e-3),
    "mg/dL": ("mass_concentration", 1e-2),
    "mg/mL": ("mass_concentration", 1.0),
    "ug/L": ("mass_concentration", 1e-6),
    "ug/dL": ("mass_concentration", 1e-5),
    "ug/mL": ("mass_concentration", 1e-3),
    "ng/L": ("mass_concentration", 1e-9),
    "ng/dL": ("mass_concentration", 1e-8),
    "ng/mL": ("mass_concentration", 1e-6),
    "pg/mL": ("mass_concentration", 1e-9),
    # Molar concentration (base: mol/L)
    "mol/L": ("molar_concentration", 1.0),
    "mmol/L": ("molar_concentration", 1e-3),
    "mmol/dL": ("molar_concentration", 1e-2),
    "umol/L": ("molar_concentration", 1e-6),
    "nmol/L": ("molar_concentration", 1e-9),
    "pmol/L": ("molar_concentration", 1e-12),
    # Catalytic activity concentration (base: U/L; 1 kat = 6e7 U, so 1 ukat/L = 60 U/L)
    "U/L": ("catalytic_activity_concentration", 1.0),
    "U/mL": ("catalytic_activity_concentration", 1e3),
    "mU/L": ("catalytic_activity_concentration", 1e-3),
    "mU/mL": ("catalytic_activity_concentration", 1.0),
    "ukat/L": ("catalytic_activity_concentration", 60.0),
    "nkat/L": ("catalytic_activity_concentration", 0.06),
}

_TEMPERATURE_UNITS = frozenset({"Cel", "[degF]", "K"})

# Lowercased alias -> canonical UCUM code
_ALIASES: dict[str, str] = {
    # Mass
    "kg": "kg",
    "g": "g",
    "gm": "g",
    "mg": "mg",
    "ug": "ug",
    "mcg": "ug",
    "ng": "ng",
    "pg": "pg",
    "lb": "[lb_av]",
    "lbs": "[lb_av]",
    "pound": "[lb_av]",
    "pounds": "[lb_av]",
    "[lb_av]": "[lb_av]",
    "oz": "[oz_av]",
    "ounce": "[oz_av]",
    "ounces": "[oz_av]",
    "[oz_av]": "[oz_av]",
    # Volume
    "l": "L",
    "dl": "dL",
    "ml": "mL",
    "ul": "uL",
    "nl": "nL",
    "fl oz": "[foz_us]",
    "[foz_us]": "[foz_us]",
    # Length
    "m": "m",
    "cm": "cm",
    "mm": "mm",
    "in": "[in_i]",
    "inch": "[in_i]",
    "inches": "[in_i]",
    "[in_i]": "[in_i]",
    "ft": "[ft_i]",
    "foot": "[ft_i]",
    "feet": "[ft_i]",
    "[ft_i]": "[ft_i]",
    # Time
    "s": "s",
    "sec": "s",
    "min": "min",
    "h": "h",
    "hr": "h",
    "d": "d",
    "day": "d",
    # Temperature
    "cel": "Cel",
    "c": "Cel",
    "°c": "Cel",
    "celsius": "Cel",
    "[degf]": "[degF]",
    "f": "[degF]",
    "°f": "[degF]",
    "fahrenheit": "[degF]",
    "k": "K",
    "kelvin": "K",
    # Pressure
    "pa": "Pa",
    "kpa": "kPa",
    "mmhg": "mm[Hg]",
    "mm[hg]": "mm[Hg]",
    # Substance
    "mol": "mol",
    "mmol": "mmol",
    "umol": "umol",
    "nmol": "nmol",
    "pmol": "pmol",
    # Mass concentration
    "g/l": "g/L",
    "g/dl": "g/dL",
    "gm/dl": "g/dL",
    "g/ml": "g/mL",
    "mg/l": "mg/L",
    "mg/dl": "mg/dL",
    "mg/ml": "mg/mL",
    "ug/l": "ug/L",
    "mcg/l": "ug/L",
    "ug/dl": "ug/dL",
    "mcg/dl": "ug/dL",
    "ug/ml": "ug/mL",
    "mcg/ml": "ug/mL",
    "ng/l": "ng/L",
    "ng/dl": "ng/dL",
    "ng/ml": "ng/mL",
    "pg/ml": "pg/mL",
    # Molar concentration
    "mol/l": "mol/L",
    "mmol/l": "mmol/L",
    "mmol/dl": "mmol/dL",
    "umol/l": "umol/L",
    "nmol/l": "nmol/L",
    "pmol/l": "pmol/L",
    # Catalytic activity concentration
    "u/l": "U/L",
    "iu/l": "U/L",
    "u/ml": "U/mL",
    "mu/l": "mU/L",
    "mu/ml": "mU/mL",
    "ukat/l": "ukat/L",
    "nkat/l": "nkat/L",
}


@dataclass(frozen=True)
class UcumConversionResult:
    """Deterministic result and provenance for a UCUM unit conversion."""

    value: float
    unit: str
    original_value: float
    original_unit: str
    canonical_from_unit: str
    dimension: str
    factor: float | None = None
    used_molar_mass: float | None = None
    rules_version: str = UCUM_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "value": self.value,
            "unit": self.unit,
            "original_value": self.original_value,
            "original_unit": self.original_unit,
            "canonical_from_unit": self.canonical_from_unit,
            "dimension": self.dimension,
            "rules_version": self.rules_version,
        }
        if self.factor is not None:
            payload["factor"] = self.factor
        if self.used_molar_mass is not None:
            payload["used_molar_mass"] = self.used_molar_mass
        return payload


def canonicalize_ucum(unit: str) -> str:
    """Normalize a clinical/UCUM unit string to its canonical UCUM code.

    Unknown unit strings are trimmed and have Unicode micro signs normalized to
    ASCII ``u``, then returned unchanged so callers can inspect or forward them.
    """
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("unit must be a non-empty string")
    cleaned = unit.strip().replace("\u00b5", "u").replace("\u03bc", "u")
    if cleaned in _LINEAR_UNITS or cleaned in _TEMPERATURE_UNITS:
        return cleaned
    lowered = cleaned.lower()
    if lowered in _ALIASES:
        return _ALIASES[lowered]
    return cleaned


def ucum_dimension(unit: str) -> str | None:
    """Return the physical dimension name for a supported UCUM unit, or ``None``."""
    canonical = canonicalize_ucum(unit)
    if canonical in _TEMPERATURE_UNITS:
        return "temperature"
    entry = _LINEAR_UNITS.get(canonical)
    return entry[0] if entry is not None else None


def are_ucum_compatible(
    from_unit: str,
    to_unit: str,
    *,
    molar_mass_g_per_mol: float | None = None,
) -> bool:
    """Return True if ``from_unit`` can be deterministically converted to ``to_unit``."""
    src_dim = ucum_dimension(from_unit)
    dst_dim = ucum_dimension(to_unit)
    if src_dim is None or dst_dim is None:
        return False
    if src_dim == dst_dim:
        return True
    if {src_dim, dst_dim} == {"mass_concentration", "molar_concentration"}:
        return (
            molar_mass_g_per_mol is not None
            and not isinstance(molar_mass_g_per_mol, bool)
            and math.isfinite(molar_mass_g_per_mol)
            and molar_mass_g_per_mol > 0
        )
    return False


def _validate_finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite")
    return fval


def _convert_temp(value: float, src: str, dst: str) -> float:
    if src == dst:
        return value
    # Convert to Celsius first
    if src == "Cel":
        c = value
    elif src == "[degF]":
        c = (value - 32.0) * 5.0 / 9.0
    elif src == "K":
        c = value - 273.15
    else:  # pragma: no cover - guarded by caller
        raise ValueError(f"unsupported temperature unit: {src}")
    if dst == "Cel":
        return c
    if dst == "[degF]":
        return c * 9.0 / 5.0 + 32.0
    if dst == "K":
        return c + 273.15
    raise ValueError(f"unsupported temperature unit: {dst}")  # pragma: no cover


def convert_ucum(
    value: float,
    from_unit: str,
    to_unit: str,
    *,
    molar_mass_g_per_mol: float | None = None,
    round_digits: int | None = None,
) -> UcumConversionResult:
    """Convert ``value`` from ``from_unit`` to ``to_unit`` deterministically.

    For cross-dimension ``mass_concentration`` <-> ``molar_concentration``
    conversions, pass ``molar_mass_g_per_mol`` (e.g. ``180.156`` for glucose,
    ``113.12`` for creatinine).
    """
    num = _validate_finite_number(value, "value")
    if round_digits is not None and (isinstance(round_digits, bool) or not isinstance(round_digits, int) or round_digits < 0):
        raise ValueError("round_digits must be a non-negative integer")
    src = canonicalize_ucum(from_unit)
    dst = canonicalize_ucum(to_unit)

    if src in _TEMPERATURE_UNITS and dst in _TEMPERATURE_UNITS:
        converted = _convert_temp(num, src, dst)
        if round_digits is not None:
            converted = round(converted, round_digits)
        return UcumConversionResult(
            value=converted,
            unit=dst,
            original_value=num,
            original_unit=from_unit,
            canonical_from_unit=src,
            dimension="temperature",
            factor=None,
            used_molar_mass=None,
        )

    src_entry = _LINEAR_UNITS.get(src)
    dst_entry = _LINEAR_UNITS.get(dst)
    if src_entry is None:
        raise ValueError(f"unsupported UCUM source unit: {from_unit!r}")
    if dst_entry is None:
        raise ValueError(f"unsupported UCUM target unit: {to_unit!r}")

    src_dim, src_scale = src_entry
    dst_dim, dst_scale = dst_entry

    used_molar: float | None = None
    if src_dim == dst_dim:
        factor = src_scale / dst_scale
        dimension = src_dim
    elif {src_dim, dst_dim} == {"mass_concentration", "molar_concentration"}:
        if molar_mass_g_per_mol is None:
            raise ValueError(
                f"converting between {src_dim} ({src}) and {dst_dim} ({dst}) "
                "requires molar_mass_g_per_mol"
            )
        molar = _validate_finite_number(molar_mass_g_per_mol, "molar_mass_g_per_mol")
        if molar <= 0:
            raise ValueError("molar_mass_g_per_mol must be positive")
        used_molar = molar
        # mass_concentration base is g/L; molar_concentration base is mol/L; g/L = mol/L * M
        if src_dim == "mass_concentration":
            factor = (src_scale / molar) / dst_scale
        else:
            factor = (src_scale * molar) / dst_scale
        dimension = f"{src_dim}->{dst_dim}"
    else:
        raise ValueError(
            f"incompatible UCUM dimensions: {from_unit!r} ({src_dim}) -> {to_unit!r} ({dst_dim})"
        )

    converted = num * factor
    if round_digits is not None:
        converted = round(converted, round_digits)
    return UcumConversionResult(
        value=converted,
        unit=dst,
        original_value=num,
        original_unit=from_unit,
        canonical_from_unit=src,
        dimension=dimension,
        factor=factor,
        used_molar_mass=used_molar,
    )


def standardize_ucum_record(
    record: Mapping[str, Any],
    *,
    target_unit: str,
    value_field: str = "value",
    unit_field: str = "unit",
    molar_mass_g_per_mol: float | None = None,
    round_digits: int | None = None,
    preserve_original: bool = True,
) -> dict[str, Any]:
    """Return a copy of ``record`` with ``value_field``/``unit_field`` converted to ``target_unit``."""
    out = dict(record)
    if value_field not in record or unit_field not in record:
        return out
    raw_value = record[value_field]
    raw_unit = record[unit_field]
    if raw_value is None or raw_unit is None or str(raw_unit).strip() == "":
        return out
    res = convert_ucum(
        raw_value,
        str(raw_unit),
        target_unit,
        molar_mass_g_per_mol=molar_mass_g_per_mol,
        round_digits=round_digits,
    )
    out[value_field] = res.value
    out[unit_field] = res.unit
    if preserve_original:
        out["ucum_conversion"] = res.to_dict()
    return out


__all__ = [
    "UCUM_RULES_VERSION",
    "UcumConversionResult",
    "are_ucum_compatible",
    "canonicalize_ucum",
    "convert_ucum",
    "standardize_ucum_record",
    "ucum_dimension",
]
