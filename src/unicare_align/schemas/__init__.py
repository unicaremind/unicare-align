"""Packaged JSON Schema wire contracts for ``unicare-align``.

Schemas are bundled inside the package so installed wheels can load them via
``importlib.resources`` without relying on a repository checkout.
"""

from __future__ import annotations

from importlib import resources
import json
from typing import Any


def list_schemas() -> tuple[str, ...]:
    """Return sorted contract schema names (without the ``.json`` suffix)."""
    root = resources.files(__package__)
    names = [
        entry.name[:-5]
        for entry in root.iterdir()
        if entry.is_file() and entry.name.endswith(".json")
    ]
    return tuple(sorted(names))


def load_schema(name: str) -> dict[str, Any]:
    """Load a bundled JSON Schema contract by name (with or without ``.json``)."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("schema name must be a non-empty string")
    stem = name.strip()
    if stem.endswith(".json"):
        stem = stem[:-5]
    if "/" in stem or "\\" in stem or ".." in stem:
        raise ValueError(f"invalid schema name: {name!r}")
    filename = f"{stem}.json"
    candidate = resources.files(__package__).joinpath(filename)
    if not candidate.is_file():
        available = ", ".join(list_schemas())
        raise ValueError(f"unknown schema {name!r} (available: {available})")
    return json.loads(candidate.read_text(encoding="utf-8"))


__all__ = ["list_schemas", "load_schema"]
