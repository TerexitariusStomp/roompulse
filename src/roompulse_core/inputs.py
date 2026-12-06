"""Capability-first input abstraction.

Real camera/NVR/vendor adapters should normalize into `ZoneMetrics` at this boundary so the
room-state/policy stack does not depend on any one camera ecosystem.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from .io_utils import read_json_bounded
from .room_state import ZoneMetrics, ZoneRole


class InputCapability(StrEnum):
    CAMERA_NATIVE_ANALYTICS = "camera-native-analytics"
    RTSP_VIDEO = "rtsp-video"
    WIFI_INFRASTRUCTURE_SENSING = "wifi-infrastructure-sensing"
    AUDIO_LEVEL = "audio-level"
    PLAYBACK_STATE = "playback-state"
    MANUAL_CALIBRATION = "manual-calibration"


class InputDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_id: str
    capability: InputCapability
    zones: list[str]
    enabled: bool = True
    metadata: dict[str, str] = {}


class ZoneMetricsSource(ABC):
    descriptor: InputDescriptor

    @abstractmethod
    def read_zone_metrics(self) -> list[ZoneMetrics]:
        """Read one normalized multi-zone measurement window."""


class StaticJSONMetricsSource(ZoneMetricsSource):
    """Calibration/demo source reading a list of zone metric objects from JSON."""

    def __init__(self, path: str | Path, descriptor: InputDescriptor | None = None) -> None:
        self.path = Path(path)
        self.descriptor = descriptor or InputDescriptor(
            input_id=str(self.path),
            capability=InputCapability.MANUAL_CALIBRATION,
            zones=[],
        )

    def read_zone_metrics(self) -> list[ZoneMetrics]:
        raw = read_json_bounded(self.path)
        if isinstance(raw, dict):
            raw = raw.get("zones", [])
        if not isinstance(raw, list):
            raise TypeError("zone metrics JSON must be a list or contain a zones list")
        return [normalize_zone_metrics(item) for item in raw]


def _first(mapping: dict[str, Any], names: tuple[str, ...], default: Any) -> Any:
    for name in names:
        if name in mapping:
            return mapping[name]
    return default


def normalize_zone_metrics(raw: dict[str, Any]) -> ZoneMetrics:
    """Normalize common camera/NVR analytics field spellings into ZoneMetrics.

    This intentionally accepts only aggregate zone metrics. Adapters must not pass person
    identities, face data, persistent device identifiers, or raw frames through this API.
    """
    forbidden = {"face", "face_embedding", "person_id", "track_id", "mac_address", "device_id"}
    present = forbidden.intersection(raw)
    if present:
        raise ValueError(f"identity-bearing fields are not valid zone metrics: {sorted(present)}")
    zone_id = str(_first(raw, ("zone_id", "zone", "id"), "unknown"))
    explicit_role = _first(raw, ("role", "zone_role"), None)
    role_text = str(explicit_role).lower() if explicit_role is not None else zone_id.lower()
    try:
        role = ZoneRole(role_text)
    except ValueError:
        role = ZoneRole.DANCEFLOOR if "dance" in role_text or "floor" in role_text else ZoneRole.OTHER
    return ZoneMetrics(
        zone_id=zone_id,
        role=role,
        occupancy=int(_first(raw, ("occupancy", "people", "count"), 0)),
        active_ratio=float(_first(raw, ("active_ratio", "participation", "participation_ratio"), 0.0)),
        motion_energy=float(_first(raw, ("motion_energy", "movement", "motion"), 0.0)),
        beat_alignment=float(_first(raw, ("beat_alignment", "beat_sync", "rhythm_alignment"), 0.0)),
        phase_coherence=float(_first(raw, ("phase_coherence", "synchrony", "coordination"), 0.0)),
        density=float(_first(raw, ("density", "crowd_density"), 0.0)),
        turbulence=float(_first(raw, ("turbulence", "crowd_turbulence"), 0.0)),
        entries=int(_first(raw, ("entries", "entered"), 0)),
        exits=int(_first(raw, ("exits", "left"), 0)),
        mean_dwell_seconds=float(_first(raw, ("mean_dwell_seconds", "dwell"), 0.0)),
        camera_confidence=float(_first(raw, ("camera_confidence", "confidence"), 1.0)),
    )
