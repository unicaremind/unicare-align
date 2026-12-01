"""Narrow optional provider ports. Implementations belong to host systems."""

from __future__ import annotations

from typing import Any, Protocol


class SnapshotStore(Protocol):
    def write(self, snapshot: Any) -> str: ...


class TerminologyPort(Protocol):
    def resolve(self, value: str, *, system: str, version: str) -> dict[str, Any]: ...


class OntologyPort(Protocol):
    def project(self, handoff: dict[str, Any], *, artifact_ref: str) -> dict[str, Any]: ...


class ReviewSink(Protocol):
    def submit(self, record: Any) -> None: ...

