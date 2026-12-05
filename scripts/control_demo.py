#!/usr/bin/env python3
"""Synthetic control-loop demonstration with a simulated playback adapter."""

from __future__ import annotations

import json

from roompulse_core.control_loop import run_control_step
from roompulse_core.playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
from roompulse_core.room_state import EnvironmentalContext, ZoneMetrics, ZoneRole


def main() -> int:
    adapter = SimulatedPlaybackAdapter()
    zone = ZoneMetrics(
        zone_id="floor",
        role=ZoneRole.DANCEFLOOR,
        occupancy=28,
        active_ratio=0.58,
        motion_energy=0.62,
        beat_alignment=0.66,
        phase_coherence=0.58,
        density=0.3,
        turbulence=0.1,
        camera_confidence=0.9,
    )
    result = run_control_step(
        [zone],
        EnvironmentalContext(track_section="buildup", bpm=124),
        GuardedPlaybackOrchestrator(adapter),
        check_resources=False,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
