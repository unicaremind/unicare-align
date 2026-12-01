"""Deterministic clinical timeline assembly, episode sessionization, and leakage-free windowing.

Designed for longitudinal EHR feature extraction, cohort construction, and
clinical AI evaluation where **temporal leakage** (accidentally including
events recorded after the prediction index time) must be structurally prevented:

* **Canonical chronological ordering** with deterministic tie-breaking
  (timestamp -> event_type -> event_id).
* **Episode sessionization**: groups each patient's events into clinical
  episodes separated by an inactivity gap (``gap_hours``).
* **Leakage-free index windowing**: slices events strictly within
  ``[index_time - lookback_hours, index_time]`` (with configurable inclusivity)
  and computes exact ``relative_hours`` from the index event.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .models import canonical_digest

TIMELINE_RULES_VERSION = "timeline-0.1.0"


def _parse_iso_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            text = text + "T00:00:00+00:00"
        dt = datetime.fromisoformat(text)
    else:
        raise ValueError(f"invalid ISO-8601 timestamp: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class TimelineEvent:
    """Normalized clinical event on a patient's longitudinal timeline."""

    patient_id: str
    event_id: str
    event_type: str
    timestamp: str  # canonical UTC ISO-8601
    payload: Mapping[str, Any]
    episode_index: int | None = None
    relative_hours: float | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "patient_id": self.patient_id,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "payload": dict(self.payload),
        }
        if self.episode_index is not None:
            out["episode_index"] = self.episode_index
        if self.relative_hours is not None:
            out["relative_hours"] = round(self.relative_hours, 6)
        return out


@dataclass(frozen=True)
class ClinicalEpisode:
    """Contiguous episode of care grouped by maximum inter-event gap."""

    patient_id: str
    episode_index: int
    start_time: str
    end_time: str
    duration_hours: float
    events: tuple[TimelineEvent, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "patient_id": self.patient_id,
            "episode_index": self.episode_index,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_hours": round(self.duration_hours, 6),
            "event_count": len(self.events),
            "events": [e.to_dict() for e in self.events],
        }


@dataclass(frozen=True)
class PatientTimeline:
    """Chronologically ordered, content-addressed timeline for a single patient."""

    patient_id: str
    events: tuple[TimelineEvent, ...]
    episodes: tuple[ClinicalEpisode, ...]
    timeline_digest: str
    rules_version: str = TIMELINE_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "patient_id": self.patient_id,
            "event_count": len(self.events),
            "episode_count": len(self.episodes),
            "events": [e.to_dict() for e in self.events],
            "episodes": [ep.to_dict() for ep in self.episodes],
            "timeline_digest": self.timeline_digest,
            "rules_version": self.rules_version,
        }


@dataclass(frozen=True)
class LeakageFreeWindow:
    """Patient events strictly bounded to a lookback window before ``index_time``."""

    patient_id: str
    index_time: str
    window_start: str
    lookback_hours: float
    include_index_time: bool
    events: tuple[TimelineEvent, ...]
    excluded_future_count: int
    window_digest: str
    rules_version: str = TIMELINE_RULES_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "patient_id": self.patient_id,
            "index_time": self.index_time,
            "window_start": self.window_start,
            "lookback_hours": self.lookback_hours,
            "include_index_time": self.include_index_time,
            "event_count": len(self.events),
            "excluded_future_count": self.excluded_future_count,
            "events": [e.to_dict() for e in self.events],
            "window_digest": self.window_digest,
            "rules_version": self.rules_version,
        }


def build_patient_timelines(
    records: Sequence[Mapping[str, Any]],
    *,
    patient_field: str = "patient_id",
    timestamp_field: str = "timestamp",
    event_type_field: str = "event_type",
    event_id_field: str = "event_id",
    episode_gap_hours: float = 72.0,
    deduplicate: bool = True,
) -> dict[str, PatientTimeline]:
    """Assemble deterministic per-patient timelines and episode sessions."""
    if episode_gap_hours <= 0:
        raise ValueError("episode_gap_hours must be positive")

    grouped: dict[str, list[tuple[datetime, str, str, dict[str, Any]]]] = {}
    for idx, row in enumerate(records):
        raw_pid = row.get(patient_field)
        if raw_pid is None or not str(raw_pid).strip():
            raise ValueError(f"record at index {idx} is missing {patient_field!r}")
        pid = str(raw_pid).strip()
        dt = _parse_iso_utc(row.get(timestamp_field))
        etype = str(row.get(event_type_field) or "event").strip()
        raw_eid = row.get(event_id_field)
        eid = str(raw_eid).strip() if raw_eid is not None and str(raw_eid).strip() else f"ev-{idx + 1}"
        payload = {
            k: v
            for k, v in row.items()
            if k not in (patient_field, timestamp_field, event_type_field, event_id_field)
        }
        grouped.setdefault(pid, []).append((dt, etype, eid, payload))

    gap_delta = timedelta(hours=episode_gap_hours)
    result: dict[str, PatientTimeline] = {}

    for pid in sorted(grouped):
        entries = grouped[pid]
        entries.sort(key=lambda item: (item[0], item[1], item[2]))

        if deduplicate:
            seen_keys: set[tuple[datetime, str, str, str]] = set()
            deduped = []
            for dt, etype, eid, payload in entries:
                key = (dt, etype, eid, canonical_digest(payload))
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                deduped.append((dt, etype, eid, payload))
            entries = deduped

        episodes_raw: list[list[tuple[datetime, str, str, dict[str, Any]]]] = []
        for entry in entries:
            if not episodes_raw or (entry[0] - episodes_raw[-1][-1][0]) > gap_delta:
                episodes_raw.append([entry])
            else:
                episodes_raw[-1].append(entry)

        all_events: list[TimelineEvent] = []
        episodes: list[ClinicalEpisode] = []
        for ep_idx, ep_entries in enumerate(episodes_raw, start=1):
            ep_events: list[TimelineEvent] = []
            for dt, etype, eid, payload in ep_entries:
                ev = TimelineEvent(
                    patient_id=pid,
                    event_id=eid,
                    event_type=etype,
                    timestamp=dt.isoformat().replace("+00:00", "Z"),
                    payload=payload,
                    episode_index=ep_idx,
                )
                ep_events.append(ev)
                all_events.append(ev)
            start_dt = ep_entries[0][0]
            end_dt = ep_entries[-1][0]
            duration_h = (end_dt - start_dt).total_seconds() / 3600.0
            episodes.append(
                ClinicalEpisode(
                    patient_id=pid,
                    episode_index=ep_idx,
                    start_time=start_dt.isoformat().replace("+00:00", "Z"),
                    end_time=end_dt.isoformat().replace("+00:00", "Z"),
                    duration_hours=duration_h,
                    events=tuple(ep_events),
                )
            )

        digest = canonical_digest({
            "rules_version": TIMELINE_RULES_VERSION,
            "patient_id": pid,
            "events": [e.to_dict() for e in all_events],
        })
        result[pid] = PatientTimeline(
            patient_id=pid,
            events=tuple(all_events),
            episodes=tuple(episodes),
            timeline_digest=digest,
        )

    return result


def extract_leakage_free_window(
    timeline: PatientTimeline,
    *,
    index_time: datetime | str,
    lookback_hours: float,
    include_index_time: bool = True,
) -> LeakageFreeWindow:
    """Slice events strictly within ``[index_time - lookback_hours, index_time]``.

    Any event strictly after ``index_time`` (or at ``index_time`` when
    ``include_index_time=False``) is excluded and counted in
    ``excluded_future_count`` to prevent temporal leakage in clinical AI models.
    """
    if lookback_hours < 0:
        raise ValueError("lookback_hours must be non-negative")
    idx_dt = _parse_iso_utc(index_time)
    start_dt = idx_dt - timedelta(hours=lookback_hours)

    selected: list[TimelineEvent] = []
    excluded_future = 0
    for ev in timeline.events:
        ev_dt = _parse_iso_utc(ev.timestamp)
        if ev_dt > idx_dt or (not include_index_time and ev_dt == idx_dt):
            excluded_future += 1
            continue
        if ev_dt < start_dt:
            continue
        rel_hours = (ev_dt - idx_dt).total_seconds() / 3600.0
        selected.append(
            TimelineEvent(
                patient_id=ev.patient_id,
                event_id=ev.event_id,
                event_type=ev.event_type,
                timestamp=ev.timestamp,
                payload=ev.payload,
                episode_index=ev.episode_index,
                relative_hours=rel_hours,
            )
        )

    idx_iso = idx_dt.isoformat().replace("+00:00", "Z")
    start_iso = start_dt.isoformat().replace("+00:00", "Z")
    digest = canonical_digest({
        "rules_version": TIMELINE_RULES_VERSION,
        "patient_id": timeline.patient_id,
        "index_time": idx_iso,
        "window_start": start_iso,
        "include_index_time": include_index_time,
        "events": [e.to_dict() for e in selected],
    })
    return LeakageFreeWindow(
        patient_id=timeline.patient_id,
        index_time=idx_iso,
        window_start=start_iso,
        lookback_hours=lookback_hours,
        include_index_time=include_index_time,
        events=tuple(selected),
        excluded_future_count=excluded_future,
        window_digest=digest,
    )


__all__ = [
    "ClinicalEpisode",
    "LeakageFreeWindow",
    "PatientTimeline",
    "TIMELINE_RULES_VERSION",
    "TimelineEvent",
    "build_patient_timelines",
    "extract_leakage_free_window",
]
