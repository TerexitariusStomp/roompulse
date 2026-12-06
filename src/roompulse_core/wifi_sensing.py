"""Privacy-preserving Wi-Fi infrastructure sensing input boundary."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .inputs import InputCapability, InputDescriptor, ZoneMetricsSource, normalize_zone_metrics
from .io_utils import read_text_bounded
from .room_state import ZoneMetrics

WIFI_FORBIDDEN_KEYS = {"mac", "mac_address", "device_id", "station_id", "client_id", "phone_id"}


def _reject_wifi_identifiers(raw: dict[str, Any]) -> None:
    present = WIFI_FORBIDDEN_KEYS.intersection(str(key).lower() for key in raw)
    if present:
        raise ValueError(f"Wi-Fi sensing input must not contain device identifiers: {sorted(present)}")


def normalize_wifi_sensing(raw: dict[str, Any]) -> ZoneMetrics:
    """Normalize aggregate CSI/radar-style Wi-Fi sensing features into ZoneMetrics.

    Accepted inputs are zone-level aggregate features such as presence_count, doppler_energy,
    amplitude_variance, and confidence. Per-device probes, MACs, and client identifiers are
    rejected at the boundary.
    """
    _reject_wifi_identifiers(raw)
    presence = int(raw.get("presence_count", raw.get("occupancy", 0)))
    doppler = float(raw.get("doppler_energy", raw.get("motion_energy", 0.0)))
    variance = float(raw.get("amplitude_variance", 0.0))
    confidence = float(raw.get("confidence", raw.get("sensing_confidence", 0.5)))
    normalized = {
        "zone_id": str(raw.get("zone_id", raw.get("zone", "unknown"))),
        "role": raw.get("role"),
        "occupancy": max(0, presence),
        "active_ratio": min(1.0, max(doppler, variance) * 1.5),
        "motion_energy": min(1.0, doppler),
        "beat_alignment": 0.0,
        "phase_coherence": 0.0,
        "density": min(1.0, float(raw.get("density", presence / 30 if presence else 0.0))),
        "turbulence": min(1.0, float(raw.get("turbulence", variance))),
        "camera_confidence": min(0.65, max(0.0, confidence)),
    }
    return normalize_zone_metrics(normalized)


class WiFiSensingJSONSource(ZoneMetricsSource):
    """Read aggregate Wi-Fi sensing rows from a JSON file or JSON-lines file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.descriptor = InputDescriptor(
            input_id=str(self.path), capability=InputCapability.WIFI_INFRASTRUCTURE_SENSING, zones=[]
        )

    def read_zone_metrics(self) -> list[ZoneMetrics]:
        text = read_text_bounded(self.path)
        try:
            raw = json.loads(text)
            rows = raw.get("zones", [raw]) if isinstance(raw, dict) else raw
        except json.JSONDecodeError:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        if not isinstance(rows, list):
            raise TypeError("Wi-Fi sensing input must be a list or contain a zones list")
        return [normalize_wifi_sensing(row) for row in rows]
