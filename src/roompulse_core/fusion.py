"""Transparent multi-sensor zone-metrics fusion."""

from __future__ import annotations

from collections import defaultdict

from .inputs import ZoneMetricsSource
from .room_state import ZoneMetrics, ZoneRole

ROLE_PRIORITY = {
    ZoneRole.DANCEFLOOR: 5,
    ZoneRole.BAR: 4,
    ZoneRole.LOUNGE: 3,
    ZoneRole.ENTRY: 2,
    ZoneRole.OTHER: 1,
}


def _weighted(rows: list[ZoneMetrics], attribute: str) -> float:
    weights = [max(0.05, row.camera_confidence) for row in rows]
    return sum(getattr(row, attribute) * weight for row, weight in zip(rows, weights, strict=True)) / sum(weights)


def fuse_zone_metrics(measurements: list[ZoneMetrics]) -> list[ZoneMetrics]:
    """Fuse overlapping aggregate zone measurements without double-counting people.

    Occupancy is confidence-weighted rather than summed because camera, Wi-Fi, and NVR inputs
    often observe the same people. Independent confirmation raises confidence but remains capped.
    """
    grouped: dict[str, list[ZoneMetrics]] = defaultdict(list)
    for measurement in measurements:
        grouped[measurement.zone_id].append(measurement)
    fused = []
    for zone_id, rows in sorted(grouped.items()):
        confidence = 1.0
        for row in rows:
            confidence *= 1.0 - max(0.0, min(0.95, row.camera_confidence))
        confidence = min(0.95, 1.0 - confidence)
        role = max((row.role for row in rows), key=lambda item: ROLE_PRIORITY[item])
        occupancy = round(_weighted(rows, "occupancy"))
        fused.append(
            ZoneMetrics(
                zone_id=zone_id,
                role=role,
                occupancy=max(0, occupancy),
                active_ratio=min(1.0, _weighted(rows, "active_ratio")),
                motion_energy=min(1.0, _weighted(rows, "motion_energy")),
                beat_alignment=min(1.0, _weighted(rows, "beat_alignment")),
                phase_coherence=min(1.0, _weighted(rows, "phase_coherence")),
                density=min(1.0, _weighted(rows, "density")),
                turbulence=min(1.0, _weighted(rows, "turbulence")),
                entries=max(row.entries for row in rows),
                exits=max(row.exits for row in rows),
                mean_dwell_seconds=max(row.mean_dwell_seconds for row in rows),
                camera_confidence=confidence,
            )
        )
    return fused


def read_fused_zone_metrics(sources: list[ZoneMetricsSource], strict: bool = False) -> tuple[list[ZoneMetrics], list[str]]:
    """Read and fuse multiple sources, returning `(metrics, source_errors)`."""
    measurements: list[ZoneMetrics] = []
    errors: list[str] = []
    for source in sources:
        try:
            measurements.extend(source.read_zone_metrics())
        except Exception as exc:
            if strict:
                raise
            errors.append(f"{source.descriptor.input_id}: {exc}")
    return fuse_zone_metrics(measurements), errors
