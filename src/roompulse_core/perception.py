"""Optional OpenCV/RTSP optical-motion ingestion.

This is intentionally a low-confidence motion-only input. It does not identify people and
must be fused with better occupancy/zone analytics before strong automation is enabled.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from .room_state import ZoneMetrics, ZoneRole


class RectZone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zone_id: str
    role: ZoneRole = ZoneRole.OTHER
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)


@dataclass(frozen=True)
class MotionReading:
    zone_id: str
    role: ZoneRole
    motion_energy: float
    active_ratio: float
    at: float


class OpticalMotionAnalyzer:
    def __init__(self, history_seconds: float = 20.0) -> None:
        self.previous = None
        self.history: dict[str, deque[tuple[float, float]]] = defaultdict(deque)
        self.history_seconds = history_seconds

    def _cv(self):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("install roompulse-core[perception] for OpenCV motion input") from exc
        return cv2, np

    def process_frame(self, frame, zones: list[RectZone], at: float | None = None) -> list[MotionReading]:
        cv2, np = self._cv()
        at = time.time() if at is None else at
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        if self.previous is None:
            self.previous = gray
            return []
        diff = cv2.absdiff(gray, self.previous)
        self.previous = gray
        _, mask = cv2.threshold(diff, 18, 255, cv2.THRESH_BINARY)
        height, width = gray.shape
        readings = []
        for zone in zones:
            x0 = int(zone.x * width)
            y0 = int(zone.y * height)
            x1 = min(width, int((zone.x + zone.width) * width))
            y1 = min(height, int((zone.y + zone.height) * height))
            if x1 <= x0 or y1 <= y0:
                continue
            zdiff = diff[y0:y1, x0:x1]
            zmask = mask[y0:y1, x0:x1]
            area = max(1, zmask.size)
            active = float(np.count_nonzero(zmask)) / area
            energy = float(np.mean(zdiff)) / 255.0
            reading = MotionReading(zone.zone_id, zone.role, min(1, energy * 4), min(1, active * 4), at)
            readings.append(reading)
            hist = self.history[zone.zone_id]
            hist.append((at, reading.motion_energy))
            while hist and at - hist[0][0] > self.history_seconds:
                hist.popleft()
        return readings

    def temporal_correlation(self, zone_id: str, bpm: float | None) -> float:
        """Estimate periodic motion alignment with a simple autocorrelation heuristic."""
        if not bpm:
            return 0.0
        cv2, np = self._cv()
        _ = cv2
        samples = list(self.history.get(zone_id, ()))
        if len(samples) < 12:
            return 0.0
        times = np.array([s[0] for s in samples], dtype=float)
        values = np.array([s[1] for s in samples], dtype=float)
        duration = times[-1] - times[0]
        if duration <= 0 or np.var(values) < 1e-6:
            return 0.0
        fps = (len(values) - 1) / duration
        lag = round(fps * 60.0 / bpm)
        if lag < 1 or lag >= len(values) // 2:
            return 0.0
        centered = values - values.mean()
        corr = float(np.corrcoef(centered[:-lag], centered[lag:])[0, 1])
        return max(0.0, min(1.0, corr if math.isfinite(corr) else 0.0))

    def phase_coherence(self, zone_ids: list[str]) -> float:
        cv2, np = self._cv()
        _ = cv2
        series = []
        for zone_id in zone_ids:
            values = np.array([v for _, v in self.history.get(zone_id, ())], dtype=float)
            if len(values) >= 8:
                series.append(values[-8:])
        if len(series) < 2:
            return 0.0
        correlations = []
        for i in range(len(series)):
            for j in range(i + 1, len(series)):
                if np.var(series[i]) > 1e-6 and np.var(series[j]) > 1e-6:
                    correlations.append(float(np.corrcoef(series[i], series[j])[0, 1]))
        if not correlations:
            return 0.0
        return max(0.0, min(1.0, sum(correlations) / len(correlations)))

    def to_zone_metrics(self, readings: list[MotionReading], zones: list[RectZone], bpm: float | None = None) -> list[ZoneMetrics]:
        by_id = {zone.zone_id: zone for zone in zones}
        ids = [reading.zone_id for reading in readings]
        coherence = self.phase_coherence(ids)
        result = []
        for reading in readings:
            # Motion area is not a person count. The small nonzero proxy permits fusion math;
            # confidence remains deliberately low so optical-flow-only operation is advisory.
            occupancy_proxy = max(1, min(20, round(reading.active_ratio * 20)))
            result.append(
                ZoneMetrics(
                    zone_id=reading.zone_id,
                    role=(by_id[reading.zone_id].role if reading.zone_id in by_id else reading.role),
                    occupancy=occupancy_proxy,
                    active_ratio=reading.active_ratio,
                    motion_energy=reading.motion_energy,
                    beat_alignment=self.temporal_correlation(reading.zone_id, bpm),
                    phase_coherence=coherence,
                    density=0.0,
                    turbulence=0.0,
                    camera_confidence=0.32,
                )
            )
        return result


class RTSPMotionSource:
    def __init__(self, url: str, zones: list[RectZone], analyzer: OpticalMotionAnalyzer | None = None):
        self.url = url
        self.zones = zones
        self.analyzer = analyzer or OpticalMotionAnalyzer()

    def read_once(self, bpm: float | None = None) -> list[ZoneMetrics]:
        cv2, _ = self.analyzer._cv()
        capture = cv2.VideoCapture(self.url)
        try:
            ok, frame = capture.read()
            if not ok:
                raise RuntimeError("could not read frame from video source")
            readings = self.analyzer.process_frame(frame, self.zones)
            return self.analyzer.to_zone_metrics(readings, self.zones, bpm)
        finally:
            capture.release()
