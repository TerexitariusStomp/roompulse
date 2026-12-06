"""Venue calibration profiles and sensor/manual count reconciliation."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .room_state import ZoneMetrics


class CalibrationObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str
    sensor_occupancy: int = Field(ge=0)
    manual_occupancy: int = Field(ge=0)
    sensor_confidence: float = Field(default=1, ge=0, le=1)
    observed_capacity: int | None = Field(default=None, ge=1)


class ZoneCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occupancy_scale: float = Field(default=1, gt=0, le=10)
    occupancy_offset: float = Field(default=0, ge=-20, le=20)
    capacity: int = Field(default=50, ge=1)
    confidence_bias: float = Field(default=0, ge=-0.5, le=0.5)
    sample_count: int = Field(default=0, ge=0)


class VenueCalibrationProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "roompulse.venue-calibration.v1"
    zones: dict[str, ZoneCalibration] = Field(default_factory=dict)
    global_confidence_scale: float = Field(default=1, gt=0, le=1)


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) != len(ys) or len(xs) < 2:
        return 0.0
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    numerator = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return 0.0
    return max(-1.0, min(1.0, numerator / (dx * dy)))


def fit_venue_calibration(observations: list[CalibrationObservation]) -> VenueCalibrationProfile:
    """Fit simple transparent per-zone calibration from manual aggregate observations."""
    grouped: dict[str, list[CalibrationObservation]] = defaultdict(list)
    for observation in observations:
        grouped[observation.zone_id].append(observation)
    zones: dict[str, ZoneCalibration] = {}
    correlations = []
    for zone, rows in grouped.items():
        sensor_total = sum(row.sensor_occupancy for row in rows)
        manual_total = sum(row.manual_occupancy for row in rows)
        scale = manual_total / sensor_total if sensor_total else 1.0
        scale = max(0.1, min(10.0, scale))
        residual = sum(row.manual_occupancy - row.sensor_occupancy * scale for row in rows) / len(rows)
        capacity = max(
            [row.observed_capacity or 0 for row in rows]
            + [math.ceil(max(row.manual_occupancy, row.sensor_occupancy * scale) * 1.25) for row in rows]
            + [1]
        )
        correlation = _pearson(
            [float(row.sensor_occupancy) for row in rows],
            [float(row.manual_occupancy) for row in rows],
        )
        correlations.append(max(0.0, correlation))
        zones[zone] = ZoneCalibration(
            occupancy_scale=scale,
            occupancy_offset=max(-20.0, min(20.0, residual)),
            capacity=capacity,
            confidence_bias=max(-0.5, min(0.5, (correlation - 0.5) * 0.3)),
            sample_count=len(rows),
        )
    confidence_scale = sum(correlations) / len(correlations) if correlations else 1.0
    return VenueCalibrationProfile(zones=zones, global_confidence_scale=max(0.2, min(1.0, confidence_scale)))


def apply_venue_calibration(zones: list[ZoneMetrics], profile: VenueCalibrationProfile) -> list[ZoneMetrics]:
    """Apply aggregate calibration without altering raw local sensor history."""
    calibrated = []
    for zone in zones:
        adjustment = profile.zones.get(zone.zone_id)
        if adjustment is None:
            calibrated.append(zone)
            continue
        occupancy = max(0, round(zone.occupancy * adjustment.occupancy_scale + adjustment.occupancy_offset))
        density = max(zone.density, min(1.0, occupancy / adjustment.capacity))
        confidence = max(
            0.0,
            min(1.0, (zone.camera_confidence + adjustment.confidence_bias) * profile.global_confidence_scale),
        )
        calibrated.append(zone.model_copy(update={"occupancy": occupancy, "density": density, "camera_confidence": confidence}))
    return calibrated


def calibration_summary(profile: VenueCalibrationProfile) -> dict[str, Any]:
    return {
        "zone_count": len(profile.zones),
        "zones": {
            zone: {
                "capacity": calibration.capacity,
                "sample_count": calibration.sample_count,
                "occupancy_scale": calibration.occupancy_scale,
            }
            for zone, calibration in sorted(profile.zones.items())
        },
        "global_confidence_scale": profile.global_confidence_scale,
    }
