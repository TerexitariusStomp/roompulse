"""Science-informed multi-zone room-state estimation primitives.

These heuristics are intentionally transparent and conservative. They are a calibration
baseline, not a claim that camera motion equals enjoyment.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class ZoneRole(StrEnum):
    DANCEFLOOR = "dancefloor"
    BAR = "bar"
    LOUNGE = "lounge"
    ENTRY = "entry"
    OTHER = "other"


class ZoneMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str = Field(min_length=1, max_length=120)
    role: ZoneRole = ZoneRole.OTHER
    occupancy: int = Field(ge=0, le=1_000_000)
    active_ratio: float = Field(ge=0, le=1)
    motion_energy: float = Field(ge=0, le=1)
    beat_alignment: float = Field(ge=0, le=1)
    phase_coherence: float = Field(ge=0, le=1)
    density: float = Field(ge=0, le=1)
    turbulence: float = Field(ge=0, le=1)
    entries: int = Field(default=0, ge=0, le=1_000_000)
    exits: int = Field(default=0, ge=0, le=1_000_000)
    mean_dwell_seconds: float = Field(default=0, ge=0, le=604800)
    camera_confidence: float = Field(default=1, ge=0, le=1)


class EnvironmentalContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    track_section: str = Field(default="unknown", max_length=120)
    bpm: float | None = Field(default=None, gt=0)
    loudness: float | None = Field(default=None, ge=0, le=1)
    lighting_energy: float | None = Field(default=None, ge=0, le=1)
    temperature_c: float | None = Field(default=None, ge=-20, le=60)
    humidity_ratio: float | None = Field(default=None, ge=0, le=1)
    co2_ppm: float | None = Field(default=None, ge=300, le=10000)
    sound_pressure_db: float | None = Field(default=None, ge=0, le=140)
    bar_pressure: float | None = Field(default=None, ge=0, le=1)
    pos_order_rate: float | None = Field(default=None, ge=0)
    event_scene: str = Field(default="unknown", max_length=120)


class RoomClassification(StrEnum):
    SAFETY_CRITICAL = "safety-critical"
    UNCERTAIN = "uncertain"
    SPARSE = "sparse"
    DRIFTING = "drifting"
    ENGAGED = "engaged"
    HEAVING = "heaving"
    MIXED = "mixed"


class RoomState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification: RoomClassification
    total_occupancy: int
    dancefloor_occupancy: int
    participation_ratio: float
    motion_energy: float
    beat_alignment: float
    phase_coherence: float
    engagement_score: float
    migration_balance: float
    safety_risk: float
    confidence: float
    zone_divergence: float


def _weighted(zones: list[ZoneMetrics], attribute: str) -> float:
    weight = sum(zone.occupancy for zone in zones)
    if weight <= 0:
        return 0.0
    return sum(getattr(zone, attribute) * zone.occupancy for zone in zones) / weight


def estimate_room_state(zones: list[ZoneMetrics], context: EnvironmentalContext | None = None) -> RoomState:
    _ = context  # Reserved for causal/calibration features; section-aware policy uses it separately.
    if not zones:
        return RoomState(
            classification=RoomClassification.UNCERTAIN,
            total_occupancy=0,
            dancefloor_occupancy=0,
            participation_ratio=0,
            motion_energy=0,
            beat_alignment=0,
            phase_coherence=0,
            engagement_score=0,
            migration_balance=0,
            safety_risk=0,
            confidence=0,
            zone_divergence=0,
        )

    total_occupancy = sum(zone.occupancy for zone in zones)
    dance_zones = [zone for zone in zones if zone.role == ZoneRole.DANCEFLOOR]
    measurement_zones = dance_zones or zones
    dancefloor_occupancy = sum(zone.occupancy for zone in dance_zones)
    participation = _weighted(measurement_zones, "active_ratio")
    motion = _weighted(measurement_zones, "motion_energy")
    beat = _weighted(measurement_zones, "beat_alignment")
    coherence = _weighted(measurement_zones, "phase_coherence")
    confidence = _weighted(measurement_zones, "camera_confidence")
    entries = sum(zone.entries for zone in measurement_zones)
    exits = sum(zone.exits for zone in measurement_zones)
    base = max(sum(zone.occupancy for zone in measurement_zones), 1)
    migration_balance = (entries - exits) / base
    max_density = max(zone.density for zone in measurement_zones)
    max_turbulence = max(zone.turbulence for zone in measurement_zones)
    safety_risk = clamp01(0.65 * max_density + 0.35 * max_turbulence)
    engagement = clamp01(
        0.25 * motion + 0.35 * beat + 0.25 * coherence + 0.15 * participation
    )
    dance_engagement = engagement
    other_zones = [zone for zone in zones if zone not in measurement_zones]
    other_motion = _weighted(other_zones, "motion_energy") if other_zones else motion
    zone_divergence = clamp01(abs(dance_engagement - other_motion))

    if max_density >= 0.85 or max_turbulence >= 0.75:
        classification = RoomClassification.SAFETY_CRITICAL
    elif confidence < 0.35 or total_occupancy == 0:
        classification = RoomClassification.UNCERTAIN
    elif dancefloor_occupancy < 4:
        classification = RoomClassification.SPARSE
    elif migration_balance < -0.08 and engagement < 0.45:
        classification = RoomClassification.DRIFTING
    elif engagement >= 0.72 and participation >= 0.55 and safety_risk < 0.65:
        classification = RoomClassification.HEAVING
    elif engagement >= 0.5:
        classification = RoomClassification.ENGAGED
    else:
        classification = RoomClassification.MIXED

    return RoomState(
        classification=classification,
        total_occupancy=total_occupancy,
        dancefloor_occupancy=dancefloor_occupancy,
        participation_ratio=clamp01(participation),
        motion_energy=clamp01(motion),
        beat_alignment=clamp01(beat),
        phase_coherence=clamp01(coherence),
        engagement_score=engagement,
        migration_balance=max(-1.0, min(1.0, migration_balance)),
        safety_risk=safety_risk,
        confidence=clamp01(confidence),
        zone_divergence=zone_divergence,
    )
